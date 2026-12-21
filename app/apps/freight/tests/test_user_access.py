import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client as HttpClient, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.authentication_gateway.models import CalculatorUserProfile
from apps.authentication_gateway.services import allowed_clients_for
from apps.clients.calculator_customer_enable import set_calculator_quoting
from apps.clients.models import Client, Customer, FreightCalculator
from apps.freight.models import CalculationAttempt
from apps.freight.services.dtos import FreightResult
from apps.freight.services.operational_ratecards import ActiveFuelFileMissing
from apps.products.models import Product


class FreightUserAccessTests(TestCase):
    def setUp(self):
        self.sth = Client.objects.create(code='STH', name='STH')
        self.other = Client.objects.create(code='OTHER', name='Other')
        self.User = get_user_model()

    def _customer(self):
        user = self.User.objects.create_user(
            username='customer@example.com',
            email='customer@example.com',
            password='test-pass',
        )
        CalculatorUserProfile.objects.create(
            user=user,
            role=CalculatorUserProfile.Role.CUSTOMER_USER,
            client_scope=CalculatorUserProfile.ClientScope.SINGLE_CLIENT,
            client=self.sth,
        )
        return user

    def _internal_selected(self):
        user = self.User.objects.create_user(
            username='internal@example.com',
            email='internal@example.com',
            password='test-pass',
        )
        profile = CalculatorUserProfile.objects.create(
            user=user,
            role=CalculatorUserProfile.Role.INTERNAL_USER,
            client_scope=CalculatorUserProfile.ClientScope.SELECTED_CLIENTS,
        )
        profile.allowed_clients.add(self.other)
        return user

    def test_anonymous_page_redirects_to_login(self):
        response = self.client.get(reverse('freight_calculator'))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response.url)

    def test_anonymous_api_returns_json_401(self):
        response = self.client.get(reverse('product_autocomplete'))
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()['error'], 'Authentication required.')

    def test_v1_accounts_match_calculator_access(self):
        url = reverse('freight_accounts_api_v1')
        self.assertEqual(self.client.get(url).status_code, 401)
        for user, account in (
            (self._customer(), self.sth),
            (self._internal_selected(), self.other),
        ):
            with self.subTest(role=user.calculator_profile.role):
                self.client.force_login(user)
                self.assertEqual(self.client.get(url).json(), {
                    'results': [{'code': account.code, 'name': account.name}],
                })
                self.assertEqual(self.client.post(url).status_code, 405)

    def test_v1_quote_enforces_session_csrf_and_account_access(self):
        url = reverse('quote_api_v1')
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {}).status_code, 401)

        browser = HttpClient(enforce_csrf_checks=True)
        browser.force_login(self._customer())
        page = browser.get(reverse('freight_calculator'))
        token = page.cookies['csrftoken'].value
        payload = {'client_code': self.other.code, 'lines': []}
        self.assertEqual(browser.post(url, payload, content_type='application/json').status_code, 403)
        response = browser.post(
            url, payload, content_type='application/json', HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['error'], 'This user cannot access the requested client.')
        for invalid_payload in ('[]', '{"client_code": 42}', '{"lines": null}'):
            with self.subTest(payload=invalid_payload):
                response = browser.post(
                    url, invalid_payload, content_type='application/json', HTTP_X_CSRFTOKEN=token,
                )
                self.assertEqual(response.status_code, 400)

    def test_customer_page_uses_assigned_client(self):
        self.client.force_login(self._customer())
        response = self.client.get(reverse('freight_calculator'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['client'], self.sth)
        self.assertContains(response, 'Estimate status')
        self.assertContains(response, 'Provisional estimates use confirmed charges only.')

    def test_customer_cannot_switch_client_in_query_string(self):
        self.client.force_login(self._customer())
        response = self.client.get(reverse('freight_calculator'), {'client': 'OTHER'})
        self.assertEqual(response.status_code, 403)

    def test_customer_cannot_query_products_for_other_client(self):
        self.client.force_login(self._customer())
        response = self.client.get(reverse('product_autocomplete'), {'client': 'OTHER'})
        self.assertEqual(response.status_code, 403)

    @patch('apps.freight.views.FreightCalculatorService.calculate', return_value=[])
    def test_calculation_uses_server_authorized_client(self, mocked_calculate):
        self.client.force_login(self._customer())
        payload = {
            'client_code': 'STH',
            'suburb': 'Adelaide',
            'state': 'SA',
            'postcode': '5000',
            'lines': [],
        }
        response = self.client.post(
            reverse('calculate_freight'),
            data=json.dumps(payload),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        request_dto = mocked_calculate.call_args.args[0]
        self.assertEqual(request_dto.client_code, 'STH')
        self.assertEqual(CalculationAttempt.objects.get().outcome, CalculationAttempt.Outcome.NO_RATES)

    @patch('apps.freight.views.FreightCalculatorService.calculate', return_value=[])
    def test_quote_toggle_blocks_and_restores_calculation_without_changing_operational_access(self, calculate):
        user = self._customer()
        self.client.force_login(user)
        customer = Customer.objects.create(code='STH', name='STH', linked_client=self.sth, source_row_number=2)
        product = Product.objects.create(client=self.sth, sku='KEEP', name='Keep product')
        payload = {'client_code': 'STH', 'suburb': 'Adelaide', 'state': 'SA', 'postcode': '5000', 'lines': []}
        quote_routes = ('calculate_freight', 'quote_api_v1')

        set_calculator_quoting(customer.pk, False)
        self.assertEqual(list(allowed_clients_for(user)), [self.sth])
        self.assertTrue(Product.objects.filter(pk=product.pk, client=self.sth).exists())
        self.assertEqual(self.client.get(reverse('freight_calculator')).status_code, 403)
        self.assertEqual(self.client.get(reverse('freight_accounts_api_v1')).json(), {'results': []})
        for route in quote_routes:
            response = self.client.post(reverse(route), payload, content_type='application/json')
            self.assertEqual(response.status_code, 403)
        calculate.assert_not_called()

        set_calculator_quoting(customer.pk, True)
        self.assertEqual(self.client.get(reverse('freight_calculator')).status_code, 200)
        for route in quote_routes:
            response = self.client.post(reverse(route), payload, content_type='application/json')
            self.assertEqual(response.status_code, 200)
        self.assertEqual(calculate.call_count, 2)
        self.sth.refresh_from_db()
        self.assertTrue(self.sth.active)

    @patch('apps.freight.views.FreightCalculatorService.calculate')
    def test_calculation_error_correlates_log_response_and_recent_admin_history(self, mocked_calculate):
        upload = SimpleNamespace(
            client=self.sth, pk=42, uploaded_file=SimpleNamespace(name='external_imports/sth/fuel/fuel.xls'),
        )
        mocked_calculate.side_effect = ActiveFuelFileMissing(upload)
        customer = self._customer()
        self.client.force_login(customer)
        with self.assertLogs('apps.freight.views', 'ERROR') as messages:
            response = self.client.post(
                reverse('calculate_freight'),
                data={'client_code': 'STH', 'suburb': 'Perth'},
                content_type='application/json',
            )
        self.assertEqual(response.status_code, 500)
        attempt = CalculationAttempt.objects.get()
        reference = str(attempt.reference)
        self.assertEqual(response.json()['error_reference'], reference)
        self.assertNotContains(response, 'external_imports', status_code=500)
        self.assertEqual(attempt.username, customer.get_username())
        self.assertEqual(attempt.outcome, CalculationAttempt.Outcome.ERROR)
        self.assertEqual(attempt.stage, 'calculate_rates')
        self.assertEqual(attempt.error_type, 'ActiveFuelFileMissing')
        self.assertIn("Active fuel upload #42", attempt.error_message)
        self.assertIn(upload.uploaded_file.name, attempt.error_message)
        self.assertIn(reference, messages.output[0])
        self.assertIn('Traceback', messages.output[0])

        customer.is_staff = True
        customer.is_superuser = True
        customer.save(update_fields=['is_staff', 'is_superuser'])
        admin_url = reverse('admin:freight_calculationattempt_changelist')
        audit_index = self.client.get(reverse('admin:app_list', args=['audit']))
        self.assertContains(audit_index, 'User Calculations History')
        audit_app, = audit_index.context['app_list']
        self.assertIn(admin_url, [model['admin_url'] for model in audit_app['models']])
        self.assertNotIn('freight', [app['app_label'] for app in audit_index.context['available_apps']])
        admin_response = self.client.get(admin_url, {'q': 'Perth'})
        self.assertContains(admin_response, 'Route / destination / user')
        self.assertContains(admin_response, '''
            <thead><tr>
                <th scope="col">User</th>
                <th scope="col">Route / destination</th>
                <th scope="col">Calculated at</th>
                <th scope="col">Customer</th>
                <th scope="col">Outcome</th>
            </tr></thead>
        ''', html=True)
        self.assertContains(admin_response, f'<td>{customer.get_username()}</td>', html=True)
        self.assertNotContains(admin_response, '<th scope="col">Reference</th>', html=True)
        self.assertNotContains(admin_response, reference)
        self.assertContains(admin_response, attempt.error_message, html=True)
        self.assertNotContains(self.client.get(admin_url, {'q': 'Adelaide'}), attempt.error_message, html=True)
        user_response = self.client.get(admin_url, {'q': customer.get_username()[:-1].upper()})
        self.assertContains(user_response, attempt.error_message, html=True)
        activity_url = reverse('admin:freight_calculationattempt_activity')
        self.assertContains(self.client.get(activity_url, {'q': 'Perth'}), reference)
        detail_url = reverse('admin:freight_calculationattempt_change', args=[attempt.pk])
        self.assertContains(self.client.get(detail_url), reference)
        CalculationAttempt.objects.filter(pk=attempt.pk).update(created_at=timezone.now() - timedelta(days=8))
        self.assertContains(self.client.get(admin_url), attempt.error_message, html=True)
        CalculationAttempt.objects.filter(pk=attempt.pk).update(created_at=timezone.now() - timedelta(days=15))
        self.assertNotContains(self.client.get(admin_url), attempt.error_message, html=True)
        self.assertNotContains(self.client.get(activity_url), reference)

    @patch('apps.freight.views.FreightCalculatorService.calculate', return_value=[])
    def test_enabled_cubic_margin_accepts_any_whole_number_from_zero_to_twenty(self, mocked_calculate):
        FreightCalculator.objects.create(
            client=self.sth,
            name='Current calculator',
            cubic_margin_enabled=True,
            cubic_margin_options=[],
        )
        self.client.force_login(self._customer())

        response = self.client.post(
            reverse('calculate_freight'),
            data=json.dumps({
                'client_code': 'STH',
                'suburb': 'Adelaide',
                'state': 'SA',
                'postcode': '5000',
                'cubic_margin_percent': '7',
                'lines': [],
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            mocked_calculate.call_args.args[0].cubic_margin_percent,
            Decimal('7'),
        )

    def test_cubic_margin_rejects_decimal_or_out_of_range_values(self):
        FreightCalculator.objects.create(
            client=self.sth,
            name='Current calculator',
            cubic_margin_enabled=True,
        )
        self.client.force_login(self._customer())

        for value in ('1.5', '-1', '21'):
            with self.subTest(value=value):
                response = self.client.post(
                    reverse('calculate_freight'),
                    data=json.dumps({
                        'client_code': 'STH',
                        'cubic_margin_percent': value,
                        'lines': [],
                    }),
                    content_type='application/json',
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json()['error'],
                    'Cubic Margin must be a whole number between 0 and 20.',
                )

    def test_calculation_rejects_tampered_client(self):
        self.client.force_login(self._customer())
        response = self.client.post(
            reverse('calculate_freight'),
            data=json.dumps({'client_code': 'OTHER', 'lines': []}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 403)

    @patch('apps.freight.views.FreightCalculatorService.calculate', return_value=[])
    def test_preselected_sku_uses_server_owned_physical_data(self, mocked_calculate):
        product = Product.objects.create(
            client=self.sth,
            sku='SAFE-1',
            freight_type='P',
            length_m='2.5',
            width_m='1.2',
            height_m='0.8',
            weight_kg='700',
            cubic_m3='2.4',
            active=True,
        )
        self.client.force_login(self._customer())

        response = self.client.post(
            reverse('calculate_freight'),
            data=json.dumps({
                'client_code': 'STH', 'suburb': 'Adelaide', 'state': 'SA',
                'postcode': '5000', 'preselect_sku': 'YES',
                'lines': [{
                    'product_id': product.pk,
                    'sku': product.sku,
                    'quantity': '2',
                    'freight_type': 'C',
                    'length_m': '99',
                    'width_m': '99',
                    'height_m': '99',
                    'weight_kg': '1',
                    'cubic_m3': '1',
                }],
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        request_line = mocked_calculate.call_args.args[0].lines[0]
        self.assertEqual(request_line.quantity, Decimal('2'))
        self.assertEqual(request_line.freight_type, 'P')
        self.assertEqual(request_line.length_m, Decimal('2.5000'))
        self.assertEqual(request_line.weight_kg, Decimal('700.0000'))
        self.assertEqual(request_line.cubic_m3, Decimal('2.400000'))

    def test_preselected_unknown_sku_is_rejected_without_product_id(self):
        self.client.force_login(self._customer())

        response = self.client.post(
            reverse('calculate_freight'),
            data=json.dumps({
                'client_code': 'STH', 'suburb': 'Adelaide', 'state': 'SA',
                'postcode': '5000', 'preselect_sku': 'YES',
                'lines': [{'sku': 'NOT-A-PRODUCT', 'quantity': '1'}],
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)

    def test_preselected_product_with_large_dimension_difference_is_rejected(self):
        product = Product.objects.create(
            client=self.sth,
            sku='CHECK-VOLUME',
            freight_type='P',
            length_m='1.2',
            width_m='1.2',
            height_m='1.2',
            weight_kg='10',
            cubic_m3='0.0864',
            active=True,
        )
        self.client.force_login(self._customer())

        response = self.client.post(
            reverse('calculate_freight'),
            data=json.dumps({
                'client_code': 'STH', 'suburb': 'Adelaide', 'state': 'SA',
                'postcode': '5000', 'preselect_sku': 'YES',
                'lines': [{
                    'product_id': product.pk,
                    'sku': product.sku,
                    'quantity': '1',
                }],
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('need confirmation', response.json()['error'])

    def test_internal_user_can_use_selected_client(self):
        self.client.force_login(self._internal_selected())
        response = self.client.get(reverse('freight_calculator'), {'client': 'OTHER'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['client'], self.other)

    def _quoted_result(self):
        return FreightResult(
            carrier='KTI',
            service='GENERAL',
            estimate_ex_gst=Decimal('123.45'),
            status='L',
            details={
                'freight_base': '100.00',
                'fuel': '23.45',
                'operational_status': 'PROVISIONAL',
                'source_versions': {'operational_workbook': {'external_file_id': 8}},
            },
        )

    @patch('apps.freight.views.FreightCalculatorService.calculate', autospec=True)
    def test_calculator_screen_returns_shareable_quote_reasons(self, calculate):
        self.client.force_login(self._customer())

        def with_trace(calculator, request):
            calculator.audit_trace.extend([
                {
                    'carrier': 'KTI', 'service': 'GENERAL', 'outcome': 'Provisional',
                    'rows': [{'outcome': 'Unresolved', 'name': 'Disaster Levy',
                              'reason': 'ZONE_TYPE_NOT_IN_ZONES_CSV', 'target_card': 1524}],
                },
                {
                    'carrier': 'TFMX', 'service': 'ROAD', 'outcome': 'No quote',
                    'reasons': ['NO_RATE'],
                },
            ])
            return [self._quoted_result()]

        calculate.side_effect = with_trace
        page = self.client.get(reverse('freight_calculator'))
        self.assertContains(page, 'Copy quote message')
        payload = {'client_code': 'STH', 'suburb': 'Adelaide', 'state': 'SA', 'postcode': '5000'}
        response = self.client.post(reverse('calculate_freight'), payload, content_type='application/json')
        data = response.json()
        self.assertEqual(data['results'][0]['estimate_ex_gst'], '123.45')
        self.assertEqual(data['quote_diagnostics'][0]['status'], 'PROVISIONAL')
        self.assertIn('Disaster Levy', data['quote_diagnostics'][0]['reasons'][0])
        self.assertEqual(data['quote_diagnostics'][1]['reasons'], ['No base freight rate matched this shipment.'])
        self.assertEqual(data['quote_reference'], str(CalculationAttempt.objects.get().reference))
        self.assertNotContains(response, '1524')
        self.assertNotContains(response, 'ZONE_TYPE_NOT_IN_ZONES_CSV')

        with override_settings(CALCULATOR_QUOTE_DIAGNOSTICS=False):
            self.assertNotContains(self.client.get(reverse('freight_calculator')), 'id="quote_diagnostics"')
            disabled = self.client.post(reverse('calculate_freight'), payload, content_type='application/json')
        self.assertNotIn('quote_diagnostics', disabled.json())
        integration = self.client.post(reverse('quote_api_v1'), payload, content_type='application/json')
        self.assertNotIn('quote_diagnostics', integration.json())

        calculate.side_effect = None
        calculate.return_value = []
        unavailable = self.client.post(reverse('calculate_freight'), payload, content_type='application/json')
        self.assertEqual(unavailable.json()['quote_diagnostics'][0]['status'], 'NO_QUOTE')

    @patch('apps.freight.views.FreightCalculatorService.calculate')
    def test_customer_api_does_not_receive_internal_cost_details(self, mocked_calculate):
        mocked_calculate.return_value = [self._quoted_result()]
        self.client.force_login(self._customer())

        response = self.client.post(
            reverse('calculate_freight'),
            data=json.dumps({
                'client_code': 'STH', 'suburb': 'Adelaide', 'state': 'SA',
                'postcode': '5000', 'lines': [],
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['results'][0]['details'], {})
        self.assertEqual(
            response.json()['results'][0]['quote_status'],
            'PROVISIONAL',
        )
        self.assertNotContains(response, 'freight_base')

    @patch('apps.freight.views.FreightCalculatorService.calculate')
    def test_internal_api_receives_breakdown_and_source_versions(self, mocked_calculate):
        mocked_calculate.return_value = [self._quoted_result()]
        self.client.force_login(self._internal_selected())

        response = self.client.post(
            reverse('calculate_freight'),
            data=json.dumps({
                'client_code': 'OTHER', 'suburb': 'Adelaide', 'state': 'SA',
                'postcode': '5000', 'lines': [],
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        details = response.json()['results'][0]['details']
        self.assertEqual(details['freight_base'], '100.00')
        self.assertEqual(
            details['source_versions']['operational_workbook']['external_file_id'],
            8,
        )
