from decimal import Decimal
from html import escape

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from apps.authentication_gateway.models import CalculatorUserProfile
from apps.authentication_gateway.services import ADMINISTRATORS_GROUP
from apps.carriers.models import Carrier, CarrierGeneralSettings, CarrierService, ClientCarrierConfig
from apps.clients.models import Client, Customer, CustomerCarrierProfileAssignment
from apps.imports.models import ExternalDataFile
from apps.imports.services.product_dimensions import cubic_dimension_confirmation_factor
from apps.imports.services.ratecard_operational import OPERATIONAL_FLAG
from apps.rates.models import CarrierOverlengthBreak, CarrierTailgateCharge


class CarrierGeneralSettingsAdminTests(TestCase):
    def test_admin_can_edit_the_shared_confirmation_factor(self):
        user = get_user_model().objects.create_superuser('admin')
        self.client.force_login(user)
        list_url = reverse('admin:carriers_carriergeneralsettings_changelist')
        change_url = reverse('admin:carriers_carriergeneralsettings_change', args=[1])
        field = 'cubic_dimension_confirmation_factor'

        self.assertRedirects(self.client.get(list_url), change_url)
        self.assertEqual(cubic_dimension_confirmation_factor(), Decimal('10'))

        fallback_field = 'dimension_fallback_source'
        invalid = self.client.post(change_url, {field: '1', fallback_field: 'NONE', '_save': 'Save'})
        self.assertIn(field, invalid.context['adminform'].form.errors)
        self.assertEqual(cubic_dimension_confirmation_factor(), Decimal('10'))

        response = self.client.post(change_url, {field: '2.375', fallback_field: 'INNER', '_save': 'Save'}, follow=True)
        self.assertEqual(response.redirect_chain, [(change_url, 302)])
        self.assertContains(response, 'was changed successfully.')
        self.assertContains(response, 'id="admin-notification-dialog"')
        self.assertEqual(cubic_dimension_confirmation_factor(), Decimal('2.375'))
        self.assertEqual(CarrierGeneralSettings.objects.get(pk=1).dimension_fallback_source, 'INNER')


class CarriersAdminTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('admin'))
        self.url = reverse('admin:carriers_carrier_changelist')
        carrier = Carrier.objects.create(code='TEST', name='Test Transport')
        self.service = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        self.other_service = CarrierService.objects.create(carrier=carrier, service_code='EXPRESS')
        customer = Client.objects.create(code='TEST', name='Test Customer')
        other_customer = Client.objects.create(code='SECOND', name='Second Test Customer')
        self.config = ClientCarrierConfig.objects.create(
            client=customer, carrier_service=self.service, ratecard='ROAD-RATE',
        )
        self.special_config = ClientCarrierConfig.objects.create(
            client=other_customer, carrier_service=self.service, ratecard='SPECIAL-RATE',
        )
        self.other_config = ClientCarrierConfig.objects.create(
            client=customer, carrier_service=self.other_service, ratecard='EXPRESS-RATE',
        )
        self.source_account = Client.objects.create(code='FILE-SOURCE', name='Rates and Zones Source')
        self.zones_source = ExternalDataFile.objects.create(
            client=self.source_account, file_type='ZONES', status='ACTIVE', original_filename='zones.csv',
        )
        rates_source = ExternalDataFile.objects.create(
            client=self.source_account, file_type='RATES', status='ACTIVE', original_filename='rates.xls',
            import_summary={OPERATIONAL_FLAG: True, 'operational_zones_source_id': self.zones_source.pk},
        )
        self.zones_source.import_summary = {OPERATIONAL_FLAG: True, 'operational_rates_source_id': rates_source.pk}
        self.zones_source.save(update_fields=['import_summary'])
        ExternalDataFile.objects.create(
            client=customer, file_type='RATES', status='ACTIVE', original_filename='unpaired-rates.xls',
            import_summary={OPERATIONAL_FLAG: True, 'operational_zones_source_id': self.zones_source.pk},
        )

    def test_bulk_action_warning_has_a_dismissible_notification(self):
        page = self.client.get(self.url)
        self.assertNotContains(page, '<ul class="messagelist">')

        response = self.client.post(self.url, {'action': 'delete_selected', 'index': '0'}, follow=True)
        self.assertContains(response, 'Items must be selected in order to perform actions on them.')
        self.assertContains(response, '<li class="warning">', count=1)
        self.assertContains(response, 'id="admin-notification-dialog" aria-labelledby="admin-notification-title"')
        self.assertContains(response, '<form method="dialog">')
        self.assertContains(response, '>Close</button>')
        self.assertTrue(CarrierService.objects.filter(pk=self.service.pk).exists())

    def test_carriers_menu_and_service_configurations(self):
        url = f'{self.url}?q=TEST'
        page = self.client.get(url)
        menu = next(app for app in page.context['available_apps'] if app['app_label'] == 'carriers')
        self.assertEqual([model['object_name'] for model in menu['models']], ['Carrier', 'CarrierGeneralSettings'])
        settings_url = reverse('admin:carriers_carriergeneralsettings_change', args=[1])
        self.assertContains(page, f'href="{settings_url}">Carriers General Settings</a>')
        self.assertNotContains(page, 'name="cubic_dimension_confirmation_factor"')
        self.assertNotContains(page, '>Client</th>')
        self.assertContains(page, f'name="service-{self.service.pk}-service_code"')
        self.assertContains(page, f'name="service-{self.service.pk}-service_name"')
        self.assertNotContains(page, '<summary>')
        self.assertNotContains(page, 'Add configuration')
        services = {item['object'].pk: item for item in page.context['carrier_rows'][0]['services']}
        road = services[self.service.pk]
        express = services[self.other_service.pk]
        self.assertEqual([item['object'] for item in road['configurations']], [self.config, self.special_config])
        self.assertEqual([item['object'] for item in express['configurations']], [self.other_config])
        for service in (road, express):
            for item in service['configurations']:
                self.assertContains(page, f'href="{escape(item["url"])}" class="carrier-config-link"')
                self.assertEqual(self.client.get(item['url']).context['original'], item['object'])
        self.assertContains(page, f'Configuration #{self.special_config.pk}')
        self.assertContains(page, '>Configurations<span')
        return_url = f'{url}#carrier-{self.service.carrier_id}'

        edit_url = road['configurations'][0]['url']
        for code in ('STH', 'BAB'):
            assigned = Customer.objects.create(code=code, name=code, source_row_number=1)
            CustomerCarrierProfileAssignment.objects.create(
                customer=assigned, profile_account=self.config.client, carrier_service=self.service,
            )
        edit_page = self.client.get(edit_url)
        self.assertContains(edit_page, f'href="{self.url}" aria-current="page">Carriers</a>')
        self.assertContains(edit_page, '<h1>TEST · Test Transport · ROAD</h1>')
        self.assertNotContains(edit_page, 'TEST · Test Transport · ROAD</h2>')
        self.assertNotContains(edit_page, 'name="client"')
        self.assertNotContains(edit_page, 'name="carrier_service"')
        self.assertNotContains(edit_page, 'name="customer_code"')
        self.assertNotContains(edit_page, 'Customer code:')
        self.assertContains(edit_page, 'Assigned customers:')
        self.assertContains(edit_page, 'BAB, STH')
        self.assertNotContains(edit_page, 'TEST TEST ROAD')
        add_url = edit_page.context['configuration_add_url']
        self.assertContains(edit_page, f'href="{escape(add_url)}" class="addlink">Add configuration')
        add_page = self.client.get(add_url)
        self.assertContains(add_page, f'href="{self.url}" aria-current="page">Carriers</a>')
        self.assertNotContains(add_page, 'name="client"')
        self.assertContains(add_page, 'name="carrier_service"')
        self.assertNotContains(add_page, 'name="customer_code"')
        self.assertEqual(str(add_page.context['adminform'].form.initial['carrier_service']), str(self.service.pk))
        self.assertEqual(add_page.context['carrier_return_url'], return_url)

        original_client_id = self.config.client_id
        original_customer_code = self.config.customer_code
        data = {
            'client': self.special_config.client_id, 'carrier_service': self.other_service.pk,
            'customer_code': 'OTHER-CODE', 'ratecard': 'UPDATED-RATE',
            'active': 'on', 'extra_surcharge': '0', 'uprate': '0', 'cubic_conversion': '0',
            'fixed_handling_charge': '0', '_save': '1',
        }
        saved_page = self.client.post(edit_url, data, follow=True)
        self.assertRedirects(saved_page, edit_url, fetch_redirect_response=False)
        self.assertContains(saved_page, 'was changed successfully.')
        self.assertEqual(saved_page.context['carrier_return_url'], return_url)
        self.config.refresh_from_db()
        self.assertEqual(self.config.client_id, original_client_id)
        self.assertEqual(self.config.customer_code, original_customer_code)
        self.assertEqual(self.config.ratecard, 'UPDATED-RATE')
        self.assertEqual(self.config.carrier_service_id, self.service.pk)

    def test_service_without_configurations_can_add_its_first_configuration(self):
        service = CarrierService.objects.create(carrier=self.service.carrier, service_code='COLLECT')
        page = self.client.get(self.url)
        row = next(row for row in page.context['carrier_rows'][0]['services'] if row['object'] == service)
        self.assertEqual(row['configurations'], [])
        service_url = row['configuration_service_url']
        self.assertContains(page, f'href="{escape(service_url)}" class="carrier-config-link">Configurations')
        self.assertNotContains(page, 'Add configuration')
        service_page = self.client.get(service_url)
        self.assertContains(service_page, f'href="{self.url}" aria-current="page">Carriers</a>')
        self.assertContains(service_page, 'No configurations available for this service.')
        add_url = service_page.context['configuration_add_url']
        self.assertContains(service_page, f'href="{escape(add_url)}" class="addlink">Add configuration')
        add_page = self.client.get(add_url)
        form = add_page.context['adminform'].form
        self.assertEqual(str(form.initial['carrier_service']), str(service.pk))
        self.assertTrue(form.fields['carrier_service'].disabled)
        self.assertEqual(add_page.context['carrier_return_url'], f'{self.url}#carrier-{service.carrier_id}')

        saved_page = self.client.post(add_url, {
            'client': self.config.client_id, 'carrier_service': self.other_service.pk,
            'customer_code': 'ACCOUNT-CODE', 'ratecard': 'FIRST-RATE',
            'extra_surcharge': '0', 'uprate': '0', 'cubic_conversion': '0',
            'fixed_handling_charge': '0', '_addanother': '1',
        }, follow=True)
        self.assertTrue(saved_page.context['adminform'].form.fields['carrier_service'].disabled)
        config = ClientCarrierConfig.objects.get(ratecard='FIRST-RATE')
        self.assertEqual(config.carrier_service_id, service.pk)
        self.assertEqual(config.client_id, self.source_account.pk)
        self.assertEqual(config.customer_code, self.source_account.code)

    def test_add_configuration_requires_a_current_paired_source(self):
        service = CarrierService.objects.create(carrier=self.service.carrier, service_code='COLLECT')
        url = f"{reverse('admin:carriers_clientcarrierconfig_add')}?carrier_service={service.pk}"
        self.assertEqual(self.client.get(url).status_code, 200)
        self.zones_source.status = 'ARCHIVED'
        self.zones_source.save(update_fields=['status'])

        page = self.client.get(url)
        self.assertContains(page, 'Add configuration requires one active Rates and Zones source account.')
        self.assertNotContains(page, 'name="_save"')
        response = self.client.post(url, {'ratecard': 'FIRST-RATE', '_save': '1'})
        self.assertContains(response, 'Add configuration requires one active Rates and Zones source account.')
        self.assertFalse(ClientCarrierConfig.objects.filter(carrier_service=service).exists())

    def test_add_configuration_rejects_an_existing_source_profile(self):
        existing = ClientCarrierConfig.objects.create(
            client=self.source_account, carrier_service=self.service, ratecard='ORIGINAL', customer_code='ORIGINAL',
        )
        url = reverse('admin:carriers_clientcarrierconfig_add')
        response = self.client.post(url, {
            'carrier_service': self.service.pk, 'ratecard': 'DUPLICATE', '_save': '1',
            'extra_surcharge': '0', 'uprate': '0', 'cubic_conversion': '0', 'fixed_handling_charge': '0',
        })
        self.assertContains(response, 'A configuration already exists for this service and source.')
        existing.refresh_from_db()
        self.assertEqual(existing.ratecard, 'ORIGINAL')
        self.assertEqual(existing.customer_code, 'ORIGINAL')

    def test_saving_carriers_preserves_selected_panel_and_individual_configurations(self):
        other_carrier = Carrier.objects.create(code='OTHER', name='Other Carrier')
        original_carrier = self.service.carrier
        page = self.client.get(self.url)
        data = {
            '_save': '1',
            'carrier_snapshot': page.context['carrier_snapshot'],
            'carrier_selection': f'carrier-{other_carrier.pk}',
            f'carrier-{original_carrier.pk}-code': original_carrier.code,
            f'carrier-{original_carrier.pk}-name': 'Updated Carrier',
            f'carrier-{original_carrier.pk}-active': 'on',
            f'carrier-{other_carrier.pk}-code': other_carrier.code,
            f'carrier-{other_carrier.pk}-name': other_carrier.name,
            f'carrier-{other_carrier.pk}-active': 'on',
        }
        for service in (self.service, self.other_service):
            data.update({
                f'service-{service.pk}-service_code': service.service_code,
                f'service-{service.pk}-service_name': service.service_name,
                f'service-{service.pk}-active': 'on',
            })
        data[f'service-{self.service.pk}-service_name'] = 'Road Freight'
        self.assertRedirects(
            self.client.post(self.url, data), f'{self.url}#carrier-{other_carrier.pk}',
            fetch_redirect_response=False,
        )
        original_carrier.refresh_from_db()
        self.assertEqual(original_carrier.name, 'Updated Carrier')
        self.service.refresh_from_db()
        self.assertEqual(self.service.service_name, 'Road Freight')
        self.assertCountEqual(
            ClientCarrierConfig.objects.filter(carrier_service=self.service).values_list('client_id', 'ratecard'),
            [(self.config.client_id, 'ROAD-RATE'), (self.special_config.client_id, 'SPECIAL-RATE')],
        )

    def test_general_settings_save_is_separate_from_services_and_configurations(self):
        url = reverse('admin:carriers_carriergeneralsettings_change', args=[1])
        field = 'cubic_dimension_confirmation_factor'
        data = {'_save': '1', 'dimension_fallback_source': 'INNER'}
        invalid = self.client.post(url, {**data, field: '1'})
        self.assertIn(field, invalid.context['adminform'].form.errors)
        self.assertEqual(cubic_dimension_confirmation_factor(), Decimal('10'))

        self.assertRedirects(self.client.post(url, {**data, field: '2.375'}), url, fetch_redirect_response=False)
        self.assertEqual(cubic_dimension_confirmation_factor(), Decimal('2.375'))
        self.assertEqual(
            ClientCarrierConfig.objects.get(pk=self.config.pk).carrier_service_id, self.service.pk,
        )
        self.assertTrue(CarrierService.objects.get(pk=self.service.pk).active)


class CarrierChargesAdminTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('admin'))
        self.url = reverse('admin:carriers_carrier_changelist')
        self.carrier = Carrier.objects.create(code='CHARGE-TEST')
        self.account = Client.objects.create(code='TEST', name='Test Customer')
        self.band = CarrierOverlengthBreak.objects.create(
            carrier=self.carrier, client=self.account, tier=1, length_from_m=2, length_to_m=3, charge=40,
        )
        self.tailgate = CarrierTailgateCharge.objects.create(carrier=self.carrier, client=self.account)

    def post_data(self):
        page = self.client.get(self.url)
        self.assertContains(page, f'name="overlength-{self.band.pk}-charge"')
        self.assertContains(page, f'name="tailgate-{self.tailgate.pk}-minimum_charge"')
        self.assertNotContains(page, '>Client</th>')
        return {
            '_save': '1',
            'carrier_snapshot': page.context['carrier_snapshot'],
            'charge_snapshot': page.context['charge_snapshot'],
            'carrier_selection': f'carrier-{self.carrier.pk}',
            f'carrier-{self.carrier.pk}-code': self.carrier.code,
            f'carrier-{self.carrier.pk}-name': '',
            f'carrier-{self.carrier.pk}-active': 'on',
            f'overlength-{self.band.pk}-tier': '1',
            f'overlength-{self.band.pk}-length_from_m': '2',
            f'overlength-{self.band.pk}-length_to_m': '3.5',
            f'overlength-{self.band.pk}-charge': '45',
            f'tailgate-{self.tailgate.pk}-minimum_charge': '25',
            f'tailgate-{self.tailgate.pk}-per_subsequent_charge': '10',
            f'tailgate-{self.tailgate.pk}-hand_unload_charge': '0',
        }

    def test_save_both_charge_sections_and_add_a_band_without_reassigning_the_account(self):
        prefix = f'new-overlength-{self.carrier.pk}-1'
        data = {**self.post_data(), f'{prefix}-tier': '2', f'{prefix}-length_from_m': '3.5',
                f'{prefix}-length_to_m': '', f'{prefix}-charge': '55'}
        self.assertRedirects(self.client.post(self.url, data), f'{self.url}#carrier-{self.carrier.pk}',
                             fetch_redirect_response=False)
        self.band.refresh_from_db()
        self.tailgate.refresh_from_db()
        self.assertEqual(self.band.charge, Decimal('45'))
        self.assertEqual(self.tailgate.minimum_charge, Decimal('25'))
        self.assertEqual(self.tailgate.client_id, self.account.pk)
        new_band = CarrierOverlengthBreak.objects.get(carrier=self.carrier, tier=2)
        self.assertEqual(new_band.client_id, self.account.pk)
        self.assertIsNone(new_band.length_to_m)

    def test_overlap_in_the_proposed_bands_prevents_both_sections_from_saving(self):
        prefix = f'new-overlength-{self.carrier.pk}-1'
        data = {**self.post_data(), f'{prefix}-tier': '2', f'{prefix}-length_from_m': '3.25',
                f'{prefix}-length_to_m': '', f'{prefix}-charge': '55'}
        page = self.client.post(self.url, data)
        self.assertContains(page, 'The length bands overlap.')
        self.band.refresh_from_db()
        self.tailgate.refresh_from_db()
        self.assertEqual(self.band.charge, Decimal('40'))
        self.assertEqual(self.tailgate.minimum_charge, Decimal('0'))

    def test_add_tailgate_to_the_only_account_already_configured_for_a_carrier(self):
        carrier = Carrier.objects.create(code='NEW-TAILGATE')
        service = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        ClientCarrierConfig.objects.create(client=self.account, carrier_service=service, ratecard='ROAD-RATE')
        url = f'{self.url}?q={carrier.code}'
        page = self.client.get(url)
        prefix = f'new-tailgate-{carrier.pk}-1'
        self.assertContains(page, 'Add charge')
        data = {
            '_save': '1', 'carrier_snapshot': page.context['carrier_snapshot'],
            'charge_snapshot': page.context['charge_snapshot'],
            f'carrier-{carrier.pk}-code': carrier.code, f'carrier-{carrier.pk}-active': 'on',
            f'service-{service.pk}-service_code': service.service_code, f'service-{service.pk}-active': 'on',
            f'{prefix}-minimum_charge': '25', f'{prefix}-per_subsequent_charge': '10',
            f'{prefix}-hand_unload_charge': '0',
        }
        self.assertRedirects(self.client.post(url, data), url)
        tailgate = CarrierTailgateCharge.objects.get(carrier=carrier)
        self.assertEqual(tailgate.client_id, self.account.pk)
        self.assertEqual(tailgate.minimum_charge, Decimal('25'))

    def test_stale_edit_cannot_overwrite_a_charge_changed_elsewhere(self):
        data = self.post_data()
        CarrierTailgateCharge.objects.filter(pk=self.tailgate.pk).update(minimum_charge=30)
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        self.tailgate.refresh_from_db()
        self.assertEqual(self.tailgate.minimum_charge, Decimal('30'))

    def test_charge_view_and_change_permissions_are_independent(self):
        staff = get_user_model().objects.create_user('staff', is_staff=True)
        group, _ = Group.objects.get_or_create(name=ADMINISTRATORS_GROUP)
        staff.groups.add(group)
        CalculatorUserProfile.objects.create(
            user=staff, role=CalculatorUserProfile.Role.INTERNAL_USER,
            client_scope=CalculatorUserProfile.ClientScope.ALL_CLIENTS,
        )
        staff.user_permissions.add(*Permission.objects.filter(codename__in=(
            'change_carrier', 'view_carrieroverlengthbreak', 'change_carriertailgatecharge',
        )))
        self.client.force_login(staff)
        page = self.client.get(self.url)
        self.assertContains(page, 'Overlength breaks')
        self.assertNotContains(page, f'name="overlength-{self.band.pk}-charge"')
        self.assertContains(page, f'name="tailgate-{self.tailgate.pk}-minimum_charge"')
