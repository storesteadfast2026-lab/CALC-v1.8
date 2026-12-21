from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.carriers.models import Carrier, CarrierService
from apps.clients.models import Client

from .models import FreightRate, FreightZone


class FreightRateAdminTests(TestCase):
    def test_freight_rate_add_and_edit_urls_are_blocked_for_superuser(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='REVIEWADMIN'))
        account = Client.objects.create(code='TEST', name='Test customer')
        carrier = Carrier.objects.create(code='TEST')
        service = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        rate = FreightRate.objects.create(client=account, carrier_service=service, zone='BRIS')
        add_url = reverse('admin:rates_freightrate_add')
        change_url = reverse('admin:rates_freightrate_change', args=[rate.pk])
        for url in (add_url, change_url):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, {'zone': 'CHANGED'}).status_code, 403)

        response = self.client.get(reverse('admin:rates_freightrate_changelist'))
        self.assertEqual(list(response.context['cl'].result_list), [rate])
        self.assertNotContains(response, f'href="{add_url}"')
        self.assertNotContains(response, f'href="{change_url}"')
        self.assertEqual(list(FreightRate.objects.values_list('zone', flat=True)), ['BRIS'])


class FreightZoneAdminTests(TestCase):
    def test_imported_zone_can_be_viewed_but_not_changed_by_superuser(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='REVIEWADMIN'))
        account = Client.objects.create(code='TEST', name='Test customer')
        carrier = Carrier.objects.create(code='TEST')
        service = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        CarrierService.objects.create(carrier=carrier, service_code='EXPRESS')
        zone = FreightZone.objects.create(
            client=account, carrier_service=service, suburb='ZILLMERE', state='QLD',
            postcode='4034', zone='BRIS', source_row=10,
        )
        detail_url = reverse('admin:rates_freightzone_change', args=[zone.pk])
        rates_url = reverse('admin:app_list', kwargs={'app_label': 'rates'})
        locations_url = reverse('admin:app_list', kwargs={'app_label': 'locations'})
        response = self.client.get(reverse('admin:rates_freightzone_changelist'), {'q': '4034'})
        self.assertContains(response, f'<a href="{locations_url}">Locations</a>')
        self.assertNotContains(response, f'href="{rates_url}"')
        changelist = response.context['cl']
        self.assertEqual(list(changelist.result_list), [zone])
        self.assertNotContains(response, f'href="{detail_url}')
        self.assertNotIn('client', changelist.list_display)
        self.assertEqual([spec.field_path for spec in changelist.filter_specs], ['state', 'carrier_service'])
        locations = next(app for app in response.context['available_apps'] if app['app_label'] == 'locations')
        zones = next(model for model in locations['models'] if model['object_name'] == 'FreightZone')
        self.assertEqual(zones['name'], 'Zones')

        response = self.client.get(detail_url)
        self.assertContains(response, f'<a href="{locations_url}">Locations</a>')
        self.assertNotContains(response, f'href="{rates_url}"')
        self.assertContains(response, 'ZILLMERE')
        self.assertContains(response, 'BRIS')
        self.assertNotIn('client', response.context['adminform'].readonly_fields)
        self.assertFalse(response.context['adminform'].form.fields)
        self.assertFalse(response.context['has_change_permission'])

        self.assertEqual(self.client.post(detail_url, {'zone': 'CHANGED'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('admin:rates_freightzone_add')).status_code, 403)
        delete_url = reverse('admin:rates_freightzone_delete', args=[zone.pk])
        self.assertEqual(self.client.post(delete_url, {'post': 'yes'}).status_code, 403)
        zone.refresh_from_db()
        self.assertEqual(zone.zone, 'BRIS')
