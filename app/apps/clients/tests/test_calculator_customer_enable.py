from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.clients.calculator_options import effective_calculator_options
from apps.clients.calculator_customer_enable import (
    CalculatorCustomerConflict, enable_calculator_customer,
)
from apps.clients.models import Client, Customer, CustomerCalculatorOptions, FreightCalculator
from apps.freight.services.request_builder import build_authorized_freight_request
from apps.freight.services.validators import ValidationError
from apps.products.models import Product


class CalculatorCustomerEnableTests(TestCase):
    def setUp(self):
        self.pon = Customer.objects.create(code='PON', name='Pon Bike', source_row_number=2)
        self.special = Customer.objects.create(
            code='*', name='All Customers', is_special=True, source_row_number=3,
        )

    def test_new_customer_creates_client_and_links_once(self):
        client, created = enable_calculator_customer(self.pon.pk)
        self.assertTrue(created)
        self.assertEqual((client.code, client.name, client.active), ('PON', 'Pon Bike', True))
        self.assertEqual(client.dimension_fallback_source, 'DEFAULT')
        self.pon.refresh_from_db()
        self.assertEqual(self.pon.linked_client, client)
        again, created = enable_calculator_customer(self.pon.pk)
        self.assertFalse(created)
        self.assertEqual((again.pk, Client.objects.count()), (client.pk, 1))

    def test_new_sth_customer_defaults_to_outer_dimensions(self):
        sth = Customer.objects.create(code='STH', name='Stenhoj', source_row_number=5)

        client, created = enable_calculator_customer(sth.pk)

        self.assertTrue(created)
        self.assertEqual(client.dimension_fallback_source, 'OUTER')

    def test_special_customer_blocked_even_if_flag_was_cleared(self):
        for is_special in (True, False):
            Customer.objects.filter(pk=self.special.pk).update(is_special=is_special)
            with self.assertRaises(CalculatorCustomerConflict):
                enable_calculator_customer(self.special.pk)
        self.assertFalse(Client.objects.exists())

    def test_existing_free_client_is_linked_without_replacing_name(self):
        existing = Client.objects.create(code='PON', name='Existing operational name', active=False)
        linked, created = enable_calculator_customer(self.pon.pk, active=True)
        existing.refresh_from_db()
        self.pon.refresh_from_db()
        self.assertEqual((linked.pk, created), (existing.pk, False))
        self.assertEqual(existing.name, 'Existing operational name')
        self.assertTrue(existing.active)
        self.assertEqual(self.pon.linked_client, existing)

    def test_existing_client_linked_elsewhere_is_a_conflict_and_does_not_change(self):
        existing = Client.objects.create(code='PON', name='Original', active=False)
        owner = Customer.objects.create(
            code='OTHER', name='Original owner', linked_client=existing, source_row_number=4,
        )
        with self.assertRaisesRegex(CalculatorCustomerConflict, 'already linked'):
            enable_calculator_customer(self.pon.pk, active=True)
        existing.refresh_from_db()
        self.pon.refresh_from_db()
        self.assertFalse(existing.active)
        self.assertIsNone(self.pon.linked_client)
        self.assertEqual(owner.linked_client_id, existing.pk)
        self.assertEqual(Client.objects.count(), 1)

    def test_product_remains_under_original_client(self):
        existing = Client.objects.create(code='PON', name='Original')
        product = Product.objects.create(client=existing, sku='A1', name='Before')
        enable_calculator_customer(self.pon.pk)
        product.refresh_from_db()
        self.assertEqual((product.pk, product.client_id, product.sku), (product.pk, existing.pk, 'A1'))

    def test_freight_accounts_admin_cannot_add_or_change_status_or_factor(self):
        user = get_user_model().objects.create_superuser('admin', 'a@example.com', 'secret')
        self.client.force_login(user)
        add_url = reverse('admin:clients_client_add')
        self.assertEqual(self.client.get(add_url).status_code, 403)
        self.assertEqual(self.client.post(add_url, {'customer': self.pon.pk, 'active': 'on'}).status_code, 403)
        self.assertFalse(Client.objects.exists())

        account, _ = enable_calculator_customer(self.pon.pk)
        account_url = reverse('admin:clients_client_change', args=[account.pk])
        page = self.client.get(account_url)
        self.assertNotContains(page, 'name="active"')
        self.assertNotContains(page, 'name="cubic_dimension_confirmation_factor"')
        original_factor = account.cubic_dimension_confirmation_factor
        response = self.client.post(account_url, {
            'code': account.code, 'name': account.name, 'dimension_fallback_source': 'OUTER',
            'cubic_dimension_confirmation_factor': '12.375', 'active': '', '_save': 'Save',
        })
        self.assertRedirects(response, account_url, fetch_redirect_response=False)
        account.refresh_from_db()
        self.assertTrue(account.active)
        self.assertEqual(account.dimension_fallback_source, 'OUTER')
        self.assertEqual(account.cubic_dimension_confirmation_factor, original_factor)

    def test_customer_admin_hides_stored_raw_data(self):
        self.client.force_login(get_user_model().objects.create_superuser('admin'))
        raw_data = {'diagnostic': 'stored customer import value'}
        self.pon.raw_data = raw_data
        self.pon.save(update_fields=['raw_data'])

        page = self.client.get(reverse('admin:clients_customer_change', args=[self.pon.pk]))
        self.assertNotContains(page, 'View raw JSON')
        self.assertNotContains(page, raw_data['diagnostic'])
        self.pon.refresh_from_db()
        self.assertEqual(self.pon.raw_data, raw_data)

    def test_customer_admin_does_not_edit_the_confirmation_factor(self):
        user = get_user_model().objects.create_superuser('admin', 'a@example.com', 'secret')
        self.client.force_login(user)
        customer_url = reverse('admin:clients_customer_change', args=[self.pon.pk])
        factor_field = 'cubic_dimension_confirmation_factor'

        account, _ = enable_calculator_customer(self.pon.pk)
        original_factor = account.cubic_dimension_confirmation_factor
        page = self.client.get(customer_url)
        self.assertNotContains(page, 'Cubic dimension confirmation factor')
        self.assertEqual(self.client.post(customer_url, {factor_field: '12.375'}).status_code, 403)
        account.refresh_from_db()
        self.assertEqual(account.cubic_dimension_confirmation_factor, original_factor)

    def test_customer_admin_saves_a_dimension_fallback_override_or_general_default(self):
        self.client.force_login(get_user_model().objects.create_superuser('admin'))
        customer_url = reverse('admin:clients_customer_change', args=[self.pon.pk])
        fallback_url = reverse('admin:clients_customer_dimension_fallback', args=[self.pon.pk])
        field = 'dimension_fallback_source'
        self.assertNotContains(self.client.get(customer_url), f'name="{field}"')
        self.assertEqual(self.client.post(fallback_url, {field: 'OUTER'}).status_code, 404)
        account, _ = enable_calculator_customer(self.pon.pk)
        self.assertEqual(self.client.get(fallback_url).status_code, 405)
        self.assertContains(self.client.get(customer_url), 'Use general default')

        for requested, expected in [('OUTER', 'OUTER'), ('INVALID', 'OUTER'), ('DEFAULT', 'DEFAULT')]:
            with self.subTest(requested=requested):
                self.assertRedirects(self.client.post(fallback_url, {field: requested}), customer_url)
                account.refresh_from_db()
                self.assertEqual(account.dimension_fallback_source, expected)

    def test_customer_admin_inherits_and_customizes_without_changing_quote_access(self):
        self.client.force_login(get_user_model().objects.create_superuser('admin'))
        customer_url = reverse('admin:clients_customer_change', args=[self.pon.pk])
        options_url = reverse('admin:clients_customer_calculator_options', args=[self.pon.pk])
        page = self.client.get(customer_url)
        self.assertContains(page, 'Save calculator options')
        self.assertContains(page, 'Enable quotes')
        content = page.content.decode()
        self.assertLess(content.index('>Freight Account</h2>'), content.index('>Calculator options</h2>'))
        defaults = page.context['display_calculator_options']
        self.assertTrue(defaults.use_general_defaults)
        self.assertFalse(defaults.custom_freight_enabled)
        self.assertFalse(defaults.cubic_margin_enabled)
        self.assertEqual(defaults.allowed_cubic_margins(), [0])
        self.assertEqual(defaults.visible_history_days, 14)
        self.assertEqual(self.client.get(options_url).status_code, 405)

        payload = {
            'use_general_defaults': 'False',
            'custom_freight_enabled': 'on',
            'cubic_margin_enabled': 'on',
            'cubic_margin_options': '[0, 10]',
            'visible_history_days': '30',
            'active': 'on',
        }
        for invalid in ({'cubic_margin_options': 'invalid'}, {'cubic_margin_options': '[21]'}):
            with self.subTest(invalid=invalid):
                self.assertRedirects(self.client.post(options_url, {**payload, **invalid}), customer_url)
                self.assertFalse(CustomerCalculatorOptions.objects.exists())

        self.assertRedirects(self.client.post(options_url, payload), customer_url)
        self.assertFalse(Client.objects.exists())
        account, _ = enable_calculator_customer(self.pon.pk, active=False)
        account.refresh_from_db()
        calculator = effective_calculator_options([account.pk])[account.pk]
        self.assertTrue(calculator.custom_freight_enabled)
        self.assertTrue(calculator.cubic_margin_enabled)
        self.assertEqual(calculator.cubic_margin_options, [0, 10])
        self.assertEqual(calculator.visible_history_days, 30)
        self.assertFalse(account.can_quote)
        quote_payload = {'preselect_sku': 'NO', 'cubic_margin_percent': '10'}
        self.assertEqual(build_authorized_freight_request(account, quote_payload).cubic_margin_percent, 10)

        self.assertRedirects(self.client.post(options_url, {'use_general_defaults': 'True'}), customer_url)
        self.assertEqual(effective_calculator_options([account.pk])[account.pk].visible_history_days, 14)
        self.assertEqual(CustomerCalculatorOptions.objects.get().visible_history_days, 30)
        with self.assertRaisesMessage(ValidationError, 'Custom freight is not enabled'):
            build_authorized_freight_request(account, quote_payload)
        self.assertEqual(self.client.post(reverse('admin:clients_customer_calculator_options',
                                                 args=[self.special.pk]), payload).status_code, 404)

        self.client.force_login(get_user_model().objects.create_user('staff', is_staff=True))
        self.assertEqual(self.client.post(options_url, payload).status_code, 403)

    def test_residential_default_can_be_changed_with_general_calculator_options(self):
        self.client.force_login(get_user_model().objects.create_superuser('admin'))
        bab = Customer.objects.create(code='BAB', name='Base Bikes', source_row_number=4)
        account, _ = enable_calculator_customer(bab.pk)
        self.assertTrue(account.residential_fee_by_default)
        customer_url = reverse('admin:clients_customer_change', args=[bab.pk])
        options_url = reverse('admin:clients_customer_calculator_options', args=[bab.pk])
        self.assertContains(self.client.get(customer_url), 'Residential fee by default')

        for choice, expected in (('', False), ('on', True)):
            payload = {'use_general_defaults': 'True', 'residential_fee_by_default': choice}
            self.assertRedirects(self.client.post(options_url, payload), customer_url)
            account.refresh_from_db()
            self.assertEqual(account.residential_fee_by_default, expected)
        self.assertFalse(CustomerCalculatorOptions.objects.filter(customer=bab).exists())

    def test_customer_admin_preserves_sth_legacy_values_and_can_restore_general_defaults(self):
        self.client.force_login(get_user_model().objects.create_superuser('admin'))
        sth = Customer.objects.create(code='STH', name='STH', source_row_number=4)
        account, _ = enable_calculator_customer(sth.pk)
        calculator = FreightCalculator.objects.create(
            client=account, name='STH', custom_freight_enabled=True, cubic_margin_enabled=True,
            cubic_margin_options=[0, 5, 10, 15, 20], visible_history_days=14,
        )
        customer_url = reverse('admin:clients_customer_change', args=[sth.pk])
        options_url = reverse('admin:clients_customer_calculator_options', args=[sth.pk])
        form = self.client.get(customer_url).context['calculator_options_form']
        self.assertFalse(form.instance.use_general_defaults)
        self.assertTrue(form['custom_freight_enabled'].value())
        self.assertTrue(form['cubic_margin_enabled'].value())
        self.assertEqual(form['cubic_margin_options'].value(), '[0, 5, 10, 15, 20]')
        self.assertEqual(form['visible_history_days'].value(), 14)
        self.assertEqual(effective_calculator_options([account.pk])[account.pk], calculator)
        self.assertRedirects(self.client.post(options_url, {'use_general_defaults': 'True'}), customer_url)
        self.assertFalse(effective_calculator_options([account.pk])[account.pk].cubic_margin_enabled)
        calculator.refresh_from_db()
        self.assertTrue(calculator.cubic_margin_enabled)
        self.assertEqual(calculator.cubic_margin_options, [0, 5, 10, 15, 20])
        account.refresh_from_db()
        self.assertTrue(account.can_quote)

    def test_allow_quotes_creates_and_toggles_an_account_without_activating_it(self):
        user = get_user_model().objects.create_superuser('admin', 'a@example.com', 'secret')
        self.client.force_login(user)
        customer_url = reverse('admin:clients_customer_change', args=[self.pon.pk])
        list_url = reverse('admin:clients_customer_changelist')
        quoting_url = reverse('admin:clients_customer_quoting', args=[self.pon.pk])

        page = self.client.get(customer_url)
        self.assertContains(page, 'Quotes disabled')
        self.assertContains(page, 'Enable quotes')
        self.assertEqual(self.client.get(quoting_url).status_code, 405)
        self.assertEqual(self.client.post(quoting_url).status_code, 400)
        self.assertRedirects(self.client.post(quoting_url, {'enabled': 'no'}), customer_url)
        self.assertFalse(Client.objects.exists())

        response = self.client.post(quoting_url, {
            'enabled': 'yes', 'from_list': 'yes', 'list_query': 'q=PON',
        }, follow=True)
        self.assertRedirects(response, f'{list_url}?q=PON')
        self.assertContains(response, 'PON is now active in the calculator and can request quotes.')
        account = Client.objects.get(code='PON')
        self.assertFalse(account.active)
        self.assertTrue(account.can_quote)
        self.assertEqual(account.name, 'Pon Bike')
        page = self.client.get(customer_url)
        self.assertContains(page, 'PON - Pon Bike · Quotes enabled')
        self.assertContains(page, 'Disable quotes')
        page = self.client.get(list_url, {'q': 'PON', 'quoting': 'yes'})
        self.assertContains(page, '<span>Active</span>', html=True)
        self.assertContains(page, 'data-filter-title="Calculator access"')
        self.assertContains(page, '<a href="?q=PON">All</a>', html=True)
        self.assertContains(page, '<li class="selected"><a href="?q=PON&amp;quoting=yes">Active</a></li>', html=True)
        self.assertContains(page, '<a href="?q=PON&amp;quoting=no">Inactive</a>', html=True)
        self.assertContains(page, '<input type="hidden" name="quoting" value="yes">', html=True)
        self.assertQuerySetEqual(page.context['cl'].result_list.values_list('code', flat=True), ['PON'])
        inactive_page = self.client.get(list_url, {'quoting': 'no'})
        self.assertNotIn('PON', inactive_page.context['cl'].result_list.values_list('code', flat=True))
        self.assertContains(page, 'id="customer-quoting-form"')
        self.assertContains(page, 'clients/admin/customer-quoting.js')
        self.assertContains(page, f'<input type="checkbox" data-quoting-url="{quoting_url}" '
                                  'aria-label="Allow quotes for PON" checked>', html=True)

        response = self.client.post(quoting_url, {'enabled': 'no', 'from_list': 'yes'}, follow=True)
        self.assertRedirects(response, list_url)
        self.assertContains(response, 'PON is now inactive in the calculator and cannot request quotes.')
        account.refresh_from_db()
        self.pon.refresh_from_db()
        self.assertFalse(account.active)
        self.assertFalse(account.can_quote)
        self.assertEqual(self.pon.linked_client_id, account.pk)
        self.assertContains(self.client.get(customer_url), 'Enable quotes')
        inactive_page = self.client.get(list_url, {'quoting': 'no'})
        self.assertIn('PON', inactive_page.context['cl'].result_list.values_list('code', flat=True))
        active_page = self.client.get(list_url, {'quoting': 'yes'})
        self.assertNotIn('PON', active_page.context['cl'].result_list.values_list('code', flat=True))

        self.assertRedirects(self.client.post(quoting_url, {'enabled': 'yes'}), customer_url)
        account.refresh_from_db()
        self.assertFalse(account.active)
        self.assertTrue(account.can_quote)
        self.assertEqual(Client.objects.count(), 1)

    def test_customer_list_uses_active_column_without_bulk_quoting_actions(self):
        self.client.force_login(get_user_model().objects.create_superuser('admin'))
        account, _ = enable_calculator_customer(self.pon.pk)
        list_url = reverse('admin:clients_customer_changelist')

        page = self.client.get(list_url)
        self.assertNotContains(page, 'name="action"')
        self.assertNotContains(page, 'admin/js/actions.js')
        self.assertContains(page, 'id="action-toggle"')
        self.assertContains(page, f'name="{ACTION_CHECKBOX_NAME}"')
        self.assertNotContains(page, 'name="open_commercial_association"')
        self.assertContains(page, f'href="{reverse("admin:clients_commercialcustomer_changelist")}"')
        self.assertContains(page, f'data-quoting-url="{reverse("admin:clients_customer_quoting", args=[self.pon.pk])}"')

        self.client.post(list_url, {'index': 0, 'action': 'set_inactive', ACTION_CHECKBOX_NAME: [self.pon.pk]})
        account.refresh_from_db()
        self.assertTrue(account.can_quote)
