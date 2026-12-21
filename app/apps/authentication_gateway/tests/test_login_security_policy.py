from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client as BrowserClient, TestCase
from django.urls import reverse

from apps.audit.models import AuditEvent
from apps.authentication_gateway.login_security import authenticator_secret, totp_code
from apps.authentication_gateway.models import (
    CalculatorUserProfile, LoginAuthenticator, LoginSecurityPolicy,
)
from apps.authentication_gateway.password_policy import SUPER_USER_POLICY_GROUP
from apps.authentication_gateway.services import CUSTOMERS_GROUP
from apps.clients.models import Client


class LoginSecurityPolicyTests(TestCase):
    password = 'local-test-password!2026'
    current_ip = '192.0.2.10'

    def setUp(self):
        self.settings_url = reverse('admin:login_security')
        self.admin = get_user_model().objects.create_superuser(
            username='security-admin', password=self.password,
        )

    def test_admin_menu_and_ip_preview_do_not_save_draft(self):
        self.client.force_login(self.admin)
        response = self.client.get(self.settings_url, REMOTE_ADDR=self.current_ip)
        self.assertContains(response, 'Test IP')
        self.assertFalse(response.context['form'].fields['test_ip'].disabled)
        menu = [row['object_name'] for row in response.context['sidebar_settings_models']]
        self.assertEqual(menu[menu.index('User') + 1], 'LoginSecurityPolicy')
        self.assertEqual(response.context['current_menu_url'], self.settings_url)
        draft = {
            'authenticator_groups': [CUSTOMERS_GROUP],
            'ip_mode': LoginSecurityPolicy.IPMode.ALLOWLIST,
            'allowlist': '192.0.2.0/24\n2001:db8::/32',
            'blocklist': '192.0.2.25',
            'test_ip': '192.0.2.25',
            'password_customers_min_characters': 12,
            'password_customers_min_digits': 2,
            'password_customers_min_symbols': 1,
        }
        response = self.client.post(self.settings_url, {**draft, 'test': ''}, REMOTE_ADDR=self.current_ip)
        self.assertContains(response, 'This IP is on the blocklist.')
        self.assertIsNone(LoginSecurityPolicy.current().authenticator_groups)
        self.assertEqual(LoginSecurityPolicy.current().password_requirements, {})
        response = self.client.post(
            self.settings_url, {**draft, 'test': '', 'test_ip': '2001:db8::1'}, REMOTE_ADDR=self.current_ip,
        )
        self.assertContains(response, 'Allowed')
        response = self.client.post(self.settings_url, draft, REMOTE_ADDR=self.current_ip)
        self.assertRedirects(response, self.settings_url, fetch_redirect_response=False)
        policy = LoginSecurityPolicy.current()
        self.assertEqual(policy.authenticator_groups, [CUSTOMERS_GROUP])
        self.assertEqual(policy.blocklist, '192.0.2.25/32')
        self.assertEqual(policy.password_requirements[CUSTOMERS_GROUP], {
            'min_characters': 12, 'min_digits': 2, 'min_symbols': 1,
        })

    def test_admin_cannot_save_a_policy_that_blocks_their_current_ip(self):
        self.client.force_login(self.admin)
        response = self.client.post(self.settings_url, {
            'ip_mode': LoginSecurityPolicy.IPMode.ALLOWLIST,
            'allowlist': '203.0.113.0/24',
        }, REMOTE_ADDR=self.current_ip)
        self.assertContains(response, 'These settings would block your current sign-in IP.')
        self.assertEqual(LoginSecurityPolicy.current().ip_mode, LoginSecurityPolicy.IPMode.BLOCKLIST)

    def test_staff_cannot_manage_security_policy(self):
        staff = get_user_model().objects.create_user(username='staff-test', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(self.settings_url).status_code, 403)

    def test_access_history_below_save_links_to_full_history(self):
        self.client.force_login(self.admin)
        for index in range(10):
            AuditEvent.objects.create(
                event_type='USER_LOGIN', actor=self.admin, message='User signed in.',
                ip_address=f'192.0.2.{index + 1}',
            )
        AuditEvent.objects.create(event_type='USER_ACTIVITY', message='Viewed page.', ip_address='203.0.113.50')
        AuditEvent.objects.create(
            event_type='USER_LOGIN_FAILED', message='Sign-in failed.', ip_address='203.0.113.10',
            metadata={'attempted_username': 'failed-sign-in-user'},
        )
        response = self.client.get(self.settings_url)
        html = response.content.decode()
        self.assertLess(html.index('value="Save settings"'), html.index('id="access-history-title"'))
        self.assertContains(response, 'failed-sign-in-user')
        self.assertEqual(len(response.context['recent_sign_ins']), 10)
        self.assertEqual(response.context['recent_sign_ins'][0]['result'], 'Failed')
        self.assertNotIn('192.0.2.1', [attempt['ip_address'] for attempt in response.context['recent_sign_ins']])
        self.assertNotContains(response, '203.0.113.50')
        full_history = reverse('admin:audit_useractivity_changelist')
        self.assertContains(response, f'<a href="{full_history}">View full history</a>', html=True)
        self.assertEqual(self.client.get(full_history).status_code, 200)

    def test_ip_rules_apply_to_both_sign_ins(self):
        LoginSecurityPolicy.objects.create(
            ip_mode=LoginSecurityPolicy.IPMode.ALLOWLIST,
            allowlist='192.0.2.0/24',
            blocklist='192.0.2.25/32',
        )
        for route in ('login', 'admin:login'):
            with self.subTest(route=route):
                url = reverse(route)
                self.assertEqual(self.client.get(url, REMOTE_ADDR=self.current_ip).status_code, 200)
                self.assertEqual(self.client.get(url, REMOTE_ADDR='192.0.2.25').status_code, 403)
                self.assertEqual(self.client.get(url, REMOTE_ADDR='203.0.113.10').status_code, 403)
        blocked = AuditEvent.objects.filter(event_type='USER_LOGIN_IP_BLOCKED')
        self.assertEqual(blocked.filter(ip_address='192.0.2.25').count(), 2)
        self.assertEqual(blocked.filter(ip_address='203.0.113.10').count(), 2)
        self.assertFalse(blocked.filter(ip_address=self.current_ip).exists())

    def test_group_requirement_and_allowlist_on_both_sign_ins(self):
        customer = get_user_model().objects.create_user(username='security-customer', password=self.password)
        customer.groups.add(Group.objects.get_or_create(name=CUSTOMERS_GROUP)[0])
        CalculatorUserProfile.objects.create(
            user=customer, calculator_access=True, role='CUSTOMER_USER', client_scope='SINGLE_CLIENT',
            client=Client.objects.create(code='STH', name='Steadfast', active=True),
        )
        policy = LoginSecurityPolicy.objects.create(
            authenticator_groups=[CUSTOMERS_GROUP],
            allowlist='192.0.2.0/24',
            blocklist='192.0.2.25/32',
        )
        verify_url = reverse('verify_login')
        for user, route in ((self.admin, 'admin:login'), (customer, 'login')):
            credentials = {'username': user.username, 'password': self.password}
            url = reverse(route)
            for address, status, challenge in (
                ('203.0.113.10', 302, user == customer),
                ('192.0.2.10', 302, False),
                ('192.0.2.25', 403, False),
            ):
                with self.subTest(route=route, address=address):
                    browser = BrowserClient()
                    response = browser.post(url, credentials, REMOTE_ADDR=address)
                    self.assertEqual(response.status_code, status)
                    self.assertEqual(response.get('Location') == verify_url, challenge)
                    expected_user_id = str(user.pk) if status == 302 and not challenge else None
                    self.assertEqual(browser.session.get('_auth_user_id'), expected_user_id)
        policy.authenticator_groups = [SUPER_USER_POLICY_GROUP]
        policy.save(update_fields=['authenticator_groups'])
        self.assertRedirects(self.client.post(
            reverse('admin:login'), {'username': self.admin.username, 'password': self.password},
            REMOTE_ADDR='203.0.113.10', HTTP_X_FORWARDED_FOR='192.0.2.10',
        ), verify_url, fetch_redirect_response=False)

    @patch('apps.authentication_gateway.login_security.time.time', return_value=1_800_000_000)
    def test_two_step_sign_in_for_admin_and_calculator(self, current_time):
        self.client = BrowserClient(enforce_csrf_checks=True)
        origin = 'http://testserver'
        LoginSecurityPolicy.objects.create(two_factor_enabled=True)
        customer = get_user_model().objects.create_user(username='security-customer', password=self.password)
        CalculatorUserProfile.objects.create(
            user=customer, calculator_access=True, role='CUSTOMER_USER', client_scope='SINGLE_CLIENT',
            client=Client.objects.create(code='STH', name='Steadfast', active=True),
        )
        verify_url = reverse('verify_login')
        for user, route in ((self.admin, 'admin:login'), (customer, 'login')):
            with self.subTest(route=route):
                login_url = reverse(route)
                login_page = self.client.get(login_url)
                credentials = {
                    'username': user.username,
                    'password': self.password,
                    'csrfmiddlewaretoken': str(login_page.context['csrf_token']),
                }
                self.assertRedirects(self.client.post(login_url, credentials, HTTP_ORIGIN=origin), verify_url)
                self.assertNotIn('_auth_user_id', self.client.session)
                setup_page = self.client.get(verify_url)
                self.assertContains(setup_page, '<meta name="referrer" content="same-origin">', html=True)
                self.assertContains(setup_page, 'src="data:image/svg+xml;base64,')
                self.assertContains(setup_page, 'Copy setup key')
                self.assertIn('no-store', setup_page['Cache-Control'])
                device = LoginAuthenticator.objects.get(user=user)
                code = totp_code(authenticator_secret(device), int(current_time.return_value) // 30)
                verification = {
                    'code': code,
                    'csrfmiddlewaretoken': str(setup_page.context['csrf_token']),
                }
                self.assertEqual(self.client.post(verify_url, verification, HTTP_ORIGIN='null').status_code, 403)
                self.assertEqual(self.client.post(verify_url, verification, HTTP_ORIGIN=origin).status_code, 302)
                self.assertEqual(self.client.session.get('_auth_user_id'), str(user.pk))
                self.client.logout()
                login_page = self.client.get(login_url)
                credentials['csrfmiddlewaretoken'] = str(login_page.context['csrf_token'])
                self.assertRedirects(self.client.post(login_url, credentials, HTTP_ORIGIN=origin), verify_url)
                code_page = self.client.get(verify_url)
                self.assertNotContains(code_page, 'src="data:image/svg+xml;base64,')
                self.assertNotContains(code_page, 'Copy setup key')
                self.assertNotContains(code_page, 'authenticator-setup-key')
                verification['csrfmiddlewaretoken'] = str(code_page.context['csrf_token'])
                response = self.client.post(verify_url, verification, HTTP_ORIGIN=origin)
                self.assertContains(response, 'already used')
                self.assertNotIn('_auth_user_id', self.client.session)
