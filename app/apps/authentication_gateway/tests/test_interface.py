from django.contrib.auth import authenticate, get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.carriers.models import Carrier
from apps.clients.models import Client
from apps.authentication_gateway.credentials import UppercaseOwnPasswordChangeForm
from apps.authentication_gateway.models import CalculatorUserProfile, InterfaceSettings


class InterfaceTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('ADMIN', password='Legacy-Mixed-789')
        self.client.force_login(self.user)
        self.carrier = Carrier.objects.create(code='TEST', name='Before')

    def test_legacy_password_and_uppercase_reset(self):
        self.assertEqual(authenticate(username='admin', password='Legacy-Mixed-789'), self.user)
        self.assertIsNone(authenticate(username='admin', password='legacy-mixed-789'))
        response = self.client.post(reverse('admin:auth_user_password_change', args=[self.user.pk]), {
            'password1': 'New-Mixed-Password-789', 'password2': 'New-Mixed-Password-789',
        })
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('NEW-MIXED-PASSWORD-789'))
        self.assertEqual(authenticate(username='AdMiN', password='new-mixed-password-789'), self.user)

    def test_own_password_form_accepts_legacy_then_stores_uppercase(self):
        form = UppercaseOwnPasswordChangeForm(self.user, {
            'old_password': 'Legacy-Mixed-789',
            'new_password1': 'Next-Mixed-Password-456', 'new_password2': 'Next-Mixed-Password-456',
        })
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.assertTrue(self.user.check_password('NEXT-MIXED-PASSWORD-456'))

    def test_customer_code_filter_and_creation_date(self):
        account = Client.objects.create(code='ABC', name='Customer display name')
        target = get_user_model().objects.create_user('CUSTOMER')
        CalculatorUserProfile.objects.create(user=target, role='CUSTOMER_USER',
                                            client_scope='SINGLE_CLIENT', client=account)
        response = self.client.get(reverse('admin:auth_user_changelist'), {'customer_code': 'ABC'})
        self.assertContains(response, 'CUSTOMER')
        self.assertEqual(list(response.context['cl'].queryset), [target])
        self.assertIn('date_joined', response.context['cl'].list_display)

    def autosave(self, token, **changes):
        data = {'code': 'TEST', 'name': 'After', 'active': 'on', '_autosave_snapshot': token}
        data.update({'services-TOTAL_FORMS': '0', 'services-INITIAL_FORMS': '0',
                     'services-MIN_NUM_FORMS': '0', 'services-MAX_NUM_FORMS': '1000'})
        data.update(changes)
        return self.client.post(reverse('admin:carriers_carrier_change', args=[self.carrier.pk]),
                                data, HTTP_X_ADMIN_AUTOSAVE='1')

    def token(self):
        response = self.client.get(reverse('admin:carriers_carrier_change', args=[self.carrier.pk]))
        return response.context['admin_autosave_snapshot']

    def test_autosave_validates_and_rejects_stale_changes(self):
        token = self.token()
        response = self.autosave(token)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['saved'])
        self.carrier.refresh_from_db()
        self.assertEqual(self.carrier.name, 'After')
        self.assertEqual(self.autosave(token, name='Overwrite').status_code, 409)
        self.assertEqual(self.autosave(response.json()['snapshot'], code='').status_code, 422)
        self.carrier.refresh_from_db()
        self.assertEqual(self.carrier.code, 'TEST')

    def test_autosave_disabled_and_permissions(self):
        token = self.token()
        InterfaceSettings.objects.update_or_create(pk=1, defaults={'autosave_enabled': False})
        self.assertEqual(self.autosave(token).status_code, 409)
        InterfaceSettings.objects.filter(pk=1).update(autosave_enabled=True)
        limited = get_user_model().objects.create_user('LIMITED', is_staff=True)
        self.client.force_login(limited)
        self.assertEqual(self.autosave(token).status_code, 403)

    def test_interface_settings_saves_ftp_email_config(self):
        url = reverse('admin:authentication_gateway_interfacesettings_change', args=[1])
        self.assertContains(self.client.get(url), 'FTP Messages')
        response = self.client.post(url, {
            'autosave_minutes': 5,
            'contact_name': 'Support team',
            'ftp_report_recipient': 'operations@example.com',
            'ftp_report_message': 'Please review the FTP import.',
            '_continue': 'Save and continue editing',
        })
        self.assertRedirects(response, url)
        saved = InterfaceSettings.objects.get(pk=1).customer_service_messages
        self.assertEqual(saved['ftp_report_recipient'], 'operations@example.com')
        self.assertEqual(saved['ftp_report_message'], 'Please review the FTP import.')
        self.assertEqual(saved['contact_name'], 'Support team')

    def test_ftp_test_email_uses_unsaved_fields_without_changing_settings(self):
        InterfaceSettings.objects.update_or_create(pk=1, defaults={'customer_service_messages': {
            'ftp_report_recipient': 'saved@example.com',
        }})
        page = reverse('admin:authentication_gateway_interfacesettings_change', args=[1])
        url = reverse('admin:authentication_gateway_interfacesettings_ftp_test')
        self.assertContains(self.client.get(page), f'data-ftp-test-url="{url}"')
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {'ftp_report_recipient': 'invalid'}).status_code, 400)
        self.assertEqual(len(mail.outbox), 0)
        response = self.client.post(url, {
            'ftp_report_recipient': 'test@example.com',
            'ftp_report_message': 'Custom introductory text.',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(mail.outbox[0].to, ['test@example.com'])
        self.assertEqual(mail.outbox[0].subject, '[Test] FTP import results')
        self.assertTrue(mail.outbox[0].body.startswith('Custom introductory text.'))
        self.assertIn('SAMPLE-SKU', mail.outbox[0].body)
        saved = InterfaceSettings.objects.get(pk=1).customer_service_messages
        self.assertEqual(saved['ftp_report_recipient'], 'saved@example.com')

    def test_new_related_records_require_manual_save(self):
        response = self.autosave(self.token(), **{
            'services-TOTAL_FORMS': '1', 'services-0-service_code': 'NEW',
            'services-0-service_name': 'New service', 'services-0-active': 'on',
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.carrier.services.exists())
        self.carrier.refresh_from_db()
        self.assertEqual(self.carrier.name, 'Before')

    def test_credentials_excluded_and_timer_validated(self):
        response = self.client.post(reverse('admin:auth_user_change', args=[self.user.pk]),
                                    {'username': 'CHANGED'}, HTTP_X_ADMIN_AUTOSAVE='1')
        self.assertEqual(response.status_code, 400)
        for minutes in (0, 121):
            with self.assertRaises(ValidationError):
                InterfaceSettings(autosave_minutes=minutes).full_clean()

    def test_carrier_list_autosave_and_conflict(self):
        url = reverse('admin:carriers_carrier_changelist')
        token = self.client.get(url).context['carrier_snapshot']
        data = {'carrier_snapshot': token, f'carrier-{self.carrier.pk}-code': 'TEST',
                f'carrier-{self.carrier.pk}-name': 'List edit',
                f'carrier-{self.carrier.pk}-active': 'on'}
        response = self.client.post(url, data, HTTP_X_ADMIN_AUTOSAVE='1')
        self.assertEqual(response.status_code, 200, response.content)
        self.carrier.refresh_from_db()
        self.assertEqual(self.carrier.name, 'List edit')
        self.assertEqual(self.client.post(url, data, HTTP_X_ADMIN_AUTOSAVE='1').status_code, 409)
        data['carrier_snapshot'] = response.json()['snapshot']
        data[f'new-service-{self.carrier.pk}-0-service_code'] = 'ROAD'
        self.assertEqual(self.client.post(url, data, HTTP_X_ADMIN_AUTOSAVE='1').status_code, 400)
