import json
from socket import AF_INET, AF_UNIX, socket
from unittest.mock import Mock, patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Permission
from django.db import OperationalError
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import resolve, reverse

from apps.authentication_gateway.models import CalculatorUserProfile
from apps.clients.models import Client

from .activity import record_activity
from .admin import EventTypeFilter
from .middleware import UserActivityMiddleware
from .models import AuditEvent, UserActivity
from .request_context import get_request_ip


@override_settings(AUDIT_TRUSTED_CADDY_SOCKET='', AUDIT_TRUSTED_PROXY_NETWORKS=[])
class RequestIPTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def ip(self, peer, forwarded=''):
        return get_request_ip(self.factory.get(
            '/', REMOTE_ADDR=peer, HTTP_X_FORWARDED_FOR=forwarded,
        ))

    def test_direct_client_cannot_spoof_ip(self):
        self.assertEqual(self.ip('198.51.100.20', '192.0.2.99'), '198.51.100.20')

    @override_settings(AUDIT_TRUSTED_PROXY_NETWORKS=['invalid-network'])
    def test_invalid_proxy_configuration_fails_closed_without_breaking_requests(self):
        with self.assertLogs('apps.audit.request_context', level='ERROR'):
            self.assertEqual(self.ip('198.51.100.20', '192.0.2.99'), '198.51.100.20')

    @override_settings(AUDIT_TRUSTED_PROXY_NETWORKS=['10.2.0.0/24'])
    def test_proxy_chain_stops_at_first_untrusted_hop(self):
        self.assertEqual(
            self.ip('10.2.0.3', '192.0.2.99, 198.51.100.20, 10.2.0.2'),
            '198.51.100.20',
        )

    @override_settings(AUDIT_TRUSTED_PROXY_NETWORKS=['10.2.0.3/32'])
    def test_malformed_chain_falls_back_to_socket_peer(self):
        self.assertEqual(self.ip('10.2.0.3', 'invalid, 198.51.100.20'), '10.2.0.3')

    @override_settings(AUDIT_TRUSTED_PROXY_NETWORKS=['2001:db8:1::/64'])
    def test_ipv6_proxy(self):
        self.assertEqual(self.ip('2001:db8:1::1', '2001:db8:2::1'), '2001:db8:2::1')

    def test_missing_or_invalid_peer_is_not_saved(self):
        self.assertIsNone(get_request_ip(None))
        self.assertIsNone(self.ip('invalid', '192.0.2.99'))

    @override_settings(AUDIT_TRUSTED_CADDY_SOCKET='/run/calc/caddy.sock')
    def test_caddy_socket_accepts_one_valid_client_address(self):
        connection = Mock(spec=socket, family=AF_UNIX)
        connection.getsockname.return_value = '/run/calc/caddy.sock'
        for forwarded, expected in (
            ('198.51.100.20', '198.51.100.20'),
            ('2001:db8::20', '2001:db8::20'),
            ('', None),
            ('invalid', None),
            ('fe80::1%eth0', None),
            ('192.0.2.1, 198.51.100.20', None),
        ):
            with self.subTest(forwarded=forwarded):
                request = self.factory.get('/', REMOTE_ADDR='', HTTP_X_FORWARDED_FOR=forwarded)
                request.META['gunicorn.socket'] = connection
                self.assertEqual(get_request_ip(request, require_forwarded_client=True), expected)

    @override_settings(AUDIT_TRUSTED_CADDY_SOCKET='/run/calc/caddy.sock')
    def test_other_unix_socket_ignores_forwarded_address(self):
        connection = Mock(spec=socket, family=AF_UNIX)
        connection.getsockname.return_value = '/run/calc/other.sock'
        request = self.factory.get('/', REMOTE_ADDR='', HTTP_X_FORWARDED_FOR='198.51.100.20')
        request.META['gunicorn.socket'] = connection
        self.assertIsNone(get_request_ip(request, require_forwarded_client=True))

    @override_settings(
        AUDIT_TRUSTED_CADDY_SOCKET='/run/calc/caddy.sock',
        AUDIT_TRUSTED_PROXY_NETWORKS=['10.2.0.0/24'],
    )
    def test_caddy_socket_mode_ignores_forwarded_addresses_on_tcp(self):
        connection = Mock(spec=socket, family=AF_INET)
        request = self.factory.get('/', REMOTE_ADDR='10.2.0.3', HTTP_X_FORWARDED_FOR='198.51.100.20')
        request.META['gunicorn.socket'] = connection
        self.assertEqual(get_request_ip(request, require_forwarded_client=True), '10.2.0.3')


class ActivityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user('audited-user', password='test-pass')
        client = Client.objects.create(code='AUDIT', name='Audit test')
        CalculatorUserProfile.objects.create(
            user=cls.user, client=client,
            role=CalculatorUserProfile.Role.CUSTOMER_USER,
            client_scope=CalculatorUserProfile.ClientScope.SINGLE_CLIENT,
        )
        cls.staff = get_user_model().objects.create_superuser(
            'audit-admin', email='audit@example.invalid', password='test-pass',
        )

    def test_login_logout_and_failed_login_are_recorded_without_secrets(self):
        response = self.client.post(reverse('login'), {
            'username': self.user.username, 'password': 'test-pass',
        }, REMOTE_ADDR='198.51.100.20')
        self.assertEqual(response.status_code, 302)
        login = AuditEvent.objects.get(event_type='USER_LOGIN')
        self.assertEqual(login.actor, self.user)
        self.assertEqual(login.ip_address, '198.51.100.20')
        self.assertEqual(login.metadata['username'], self.user.username)
        self.assertEqual(AuditEvent.objects.count(), 1)
        self.client.post(reverse('logout'))
        self.assertEqual(AuditEvent.objects.get(event_type='USER_LOGOUT').actor, self.user)
        self.client.post(reverse('login'), {
            'username': 'unknown', 'password': 'super-secret', 'token': 'secret-token',
        })
        failed = AuditEvent.objects.get(event_type='USER_LOGIN_FAILED')
        self.assertIsNone(failed.actor)
        self.assertEqual(failed.metadata['attempted_username'], 'unknown')
        serialised = json.dumps(list(AuditEvent.objects.values('message', 'metadata')))
        for secret in ('test-pass', 'super-secret', 'secret-token', 'password'):
            self.assertNotIn(secret, serialised)

    def test_valid_credentials_without_calculator_access_are_audited_as_denied(self):
        get_user_model().objects.create_user('no-access', password='test-pass')
        response = self.client.post(reverse('login'), {
            'username': 'no-access', 'password': 'test-pass',
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(AuditEvent.objects.filter(event_type='USER_LOGIN_DENIED').exists())
        self.assertFalse(AuditEvent.objects.filter(event_type='USER_LOGIN').exists())

    def test_admin_login_is_also_audited(self):
        response = self.client.post(reverse('admin:login'), {
            'username': self.staff.username, 'password': 'test-pass', 'next': '/admin/',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(AuditEvent.objects.get(event_type='USER_LOGIN').actor, self.staff)

    def test_activity_records_action_status_object_and_not_body_or_query(self):
        request = RequestFactory().post(
            '/estimates/PRIVATE-REF/print/?token=query-secret', {'password': 'body-secret'},
            REMOTE_ADDR='198.51.100.20',
        )
        request.user = self.user
        request.resolver_match = resolve('/estimates/PRIVATE-REF/print/')
        response = UserActivityMiddleware(lambda req: HttpResponse(status=403))(request)
        self.assertEqual(response.status_code, 403)
        event = AuditEvent.objects.get(event_type='USER_ACTIVITY')
        self.assertEqual(event.metadata['status_code'], 403)
        self.assertEqual(event.metadata['objects'], {'reference': 'PRIVATE-REF'})
        self.assertEqual(event.metadata['view'], 'saved_estimates:print')
        self.assertEqual(event.severity, 'WARNING')
        self.assertEqual(event.actor, self.user)
        self.assertEqual(event.ip_address, '198.51.100.20')
        self.assertNotIn('query-secret', json.dumps(event.metadata))
        self.assertNotIn('body-secret', json.dumps(event.metadata))

    def test_anonymous_and_background_requests_are_excluded(self):
        middleware = UserActivityMiddleware(lambda req: HttpResponse())
        for path, user in [('/', AnonymousUser()), ('/health/', self.user),
                           ('/api/suburbs/', self.user), ('/api/estimates/status/', self.user)]:
            request = RequestFactory().get(path)
            request.user = user
            request.resolver_match = resolve(path)
            middleware(request)
        self.assertFalse(AuditEvent.objects.exists())

    def test_authenticated_http_requests_are_recorded(self):
        self.client.force_login(self.staff)
        self.client.get(reverse('admin:index'))
        event = AuditEvent.objects.get(event_type='USER_ACTIVITY')
        self.assertEqual(event.metadata['view'], 'admin:index')
        self.assertEqual(event.metadata['status_code'], 200)

    def test_audit_database_failure_does_not_break_action_or_transaction(self):
        request = RequestFactory().get('/')
        request.user = self.user
        with patch('apps.audit.activity.AuditEvent.objects.create', side_effect=OperationalError('offline')):
            with self.assertLogs('apps.audit.activity', level='ERROR'):
                response = UserActivityMiddleware(lambda req: HttpResponse())(request)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(get_user_model().objects.filter(pk=self.user.pk).exists())

    def test_username_snapshot_survives_account_rename(self):
        record_activity(RequestFactory().get('/'), 'USER_ACTIVITY', 'Viewed page.', actor=self.user)
        get_user_model().objects.filter(pk=self.user.pk).update(username='renamed')
        self.assertEqual(AuditEvent.objects.get().metadata['username'], 'audited-user')


class AuditAdminViewsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_superuser(
            'audit-admin', email='audit@example.invalid', password='test-pass',
        )
        cls.system = AuditEvent.objects.create(event_type='FTP_TEST', message='System event')
        cls.activity = AuditEvent.objects.create(
            actor=cls.staff, event_type='USER_LOGIN', message='Login event', ip_address='198.51.100.20',
        )

    def setUp(self):
        self.client.force_login(self.staff)
        self.request = RequestFactory().get('/admin/')
        self.request.user = self.staff

    def test_system_audit_menu_and_partitioned_results(self):
        index = self.client.get(reverse('admin:index'))
        self.assertNotContains(index, reverse('admin:audit_useractivity_changelist'))
        self.assertContains(index, reverse('admin:audit_auditevent_changelist'))
        system = admin.site._registry[AuditEvent].get_queryset(self.request)
        users = admin.site._registry[UserActivity].get_queryset(self.request)
        self.assertIn(self.system, system)
        self.assertNotIn(self.activity, system)
        self.assertIn(self.activity.pk, users.values_list('pk', flat=True))
        self.assertNotIn(self.system.pk, users.values_list('pk', flat=True))

    def test_dates_render_without_links_to_event_details(self):
        for model_name, event in (('auditevent', self.system), ('useractivity', self.activity)):
            with self.subTest(model_name=model_name):
                response = self.client.get(reverse(f'admin:audit_{model_name}_changelist'))
                detail_url = reverse(f'admin:audit_{model_name}_change', args=[event.pk])
                self.assertContains(response, '<td class="field-created_at nowrap">')
                self.assertNotContains(response, f'href="{detail_url}"')

    def test_filters_only_offer_events_in_their_own_view(self):
        for model, expected, excluded in [
            (AuditEvent, 'FTP_TEST', 'USER_LOGIN'), (UserActivity, 'USER_LOGIN', 'FTP_TEST'),
        ]:
            model_admin = admin.site._registry[model]
            event_filter = EventTypeFilter(self.request, {}, model, model_admin)
            types = dict(event_filter.lookups(self.request, model_admin))
            self.assertIn(expected, types)
            self.assertNotIn(excluded, types)

    def test_user_search_ip_search_and_event_filter(self):
        url = reverse('admin:audit_useractivity_changelist')
        for query in [{'q': '198.51.100.20'}, {'q': self.staff.username}, {'event_type': 'USER_LOGIN'}]:
            response = self.client.get(url, query)
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, 'Login event')
            self.assertNotContains(response, 'System event')

    def test_both_views_are_read_only_and_cross_view_object_access_is_blocked(self):
        for model in (AuditEvent, UserActivity):
            model_admin = admin.site._registry[model]
            self.assertFalse(model_admin.has_add_permission(self.request))
            self.assertFalse(model_admin.has_change_permission(self.request))
            self.assertFalse(model_admin.has_delete_permission(self.request))
        response = self.client.get(reverse('admin:audit_useractivity_change', args=[self.system.pk]))
        self.assertEqual(response.status_code, 302)
        response = self.client.get(reverse('admin:audit_auditevent_change', args=[self.activity.pk]))
        self.assertEqual(response.status_code, 302)

    def test_existing_audit_permission_applies_to_both_views(self):
        reader = get_user_model().objects.create_user('reader', is_staff=True)
        self.request.user = reader
        users_admin = admin.site._registry[UserActivity]
        self.assertFalse(users_admin.has_view_permission(self.request))
        self.assertFalse(users_admin.has_module_permission(self.request))
        reader.user_permissions.add(Permission.objects.get(codename='view_auditevent'))
        self.request.user = get_user_model().objects.get(pk=reader.pk)
        self.assertTrue(users_admin.has_view_permission(self.request))
        self.assertTrue(admin.site._registry[AuditEvent].has_view_permission(self.request))
