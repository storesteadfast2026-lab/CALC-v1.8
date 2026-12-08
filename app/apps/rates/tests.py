from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.carriers.models import Carrier, CarrierService
from apps.clients.models import Client

from .models import FreightZone


class FreightZoneAdminTests(TestCase):
    def test_imported_zone_can_be_viewed_but_not_changed_by_superuser(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='REVIEWADMIN'))
        account = Client.objects.create(code='TEST', name='Test customer')
        carrier = Carrier.objects.create(code='TEST')
        service = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        zone = FreightZone.objects.create(
            client=account, carrier_service=service, suburb='ZILLMERE', state='QLD',
            postcode='4034', zone='BRIS', source_row=10,
        )
        detail_url = reverse('admin:rates_freightzone_change', args=[zone.pk])
        response = self.client.get(detail_url)
        self.assertContains(response, 'ZILLMERE')
        self.assertFalse(response.context['adminform'].form.fields)
        self.assertFalse(response.context['has_change_permission'])

        self.assertEqual(self.client.post(detail_url, {'zone': 'CHANGED'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('admin:rates_freightzone_add')).status_code, 403)
        delete_url = reverse('admin:rates_freightzone_delete', args=[zone.pk])
        self.assertEqual(self.client.post(delete_url, {'post': 'yes'}).status_code, 403)
        zone.refresh_from_db()
        self.assertEqual(zone.zone, 'BRIS')
