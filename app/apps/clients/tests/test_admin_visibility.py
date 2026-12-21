from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase

from apps.clients.models import Client, FreightCalculator


class ClientAdminVisibilityTests(TestCase):
    def test_client_remains_registered_in_admin(self):
        self.assertTrue(admin.site.is_registered(Client))

    def test_clients_menu_shows_customers_and_hides_legacy_configuration(self):
        request = RequestFactory().get('/admin/')
        request.user = get_user_model()(is_active=True, is_staff=True, is_superuser=True)

        clients_app, = admin.site.get_app_list(request, app_label='clients')
        model_names = [model['object_name'] for model in clients_app['models']]
        self.assertIn('Customer', model_names)
        self.assertNotIn('Client', model_names)
        self.assertNotIn('FreightCalculator', model_names)

    def test_freight_calculator_screen_is_removed_from_admin(self):
        self.assertFalse(admin.site.is_registered(FreightCalculator))
        user = get_user_model().objects.create_superuser(username='admin')
        self.client.force_login(user)

        response = self.client.get('/admin/clients/freightcalculator/2/change/')

        self.assertEqual(response.status_code, 404)
