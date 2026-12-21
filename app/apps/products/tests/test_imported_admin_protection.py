from decimal import Decimal

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.carriers.models import Carrier, CarrierService, ClientCarrierConfig
from apps.clients.models import Client, Customer
from apps.imports.models import (
    GlobalStockSourceRow, ProductSourceRow, RateCardLine, StockSourceRow, ZoneSourceRow,
)
from apps.locations.models import FromAddress, Suburb
from apps.products.models import Product


class ImportedAdminProtectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_superuser(username='REVIEWADMIN')
        cls.account = Client.objects.create(code='STH', name='Test customer')
        cls.product = Product.objects.create(
            client=cls.account, sku='IMPORTED', name='Original', weight_kg=Decimal('12'),
            source_row=10,
        )
        cls.suburb = Suburb.objects.create(suburb_name='ADELAIDE', state='SA', postcode='5000')

    def setUp(self):
        self.client.force_login(self.user)
        self.request = RequestFactory().get('/admin/')
        self.request.user = self.user

    def test_product_post_only_changes_active_even_for_superuser(self):
        url = reverse('admin:products_product_change', args=[self.product.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.context['adminform'].form.fields), {'active'})
        response = self.client.post(url, {
            'sku': 'TAMPERED', 'name': 'Changed', 'weight_kg': '999',
            'client': '999999', 'source_row': '99', '_save': 'Save',
        })
        self.assertEqual(response.status_code, 302)
        self.product.refresh_from_db()
        self.assertFalse(self.product.active)
        self.assertEqual(self.product.sku, 'IMPORTED')
        self.assertEqual(self.product.name, 'Original')
        self.assertEqual(self.product.weight_kg, Decimal('12'))
        self.assertEqual(self.product.client_id, self.account.pk)
        self.assertEqual(self.product.source_row, 10)
        self.assertEqual(self.client.post(url, {'active': 'on', '_save': 'Save'}).status_code, 302)
        self.product.refresh_from_db()
        self.assertTrue(self.product.active)

    def test_catalog_cannot_add_or_delete_products_directly(self):
        self.assertEqual(self.client.post(reverse('admin:products_product_add'), {}).status_code, 403)
        self.assertEqual(self.client.post(
            reverse('admin:products_product_delete', args=[self.product.pk]), {'post': 'yes'},
        ).status_code, 403)
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())

    def test_suburb_remains_visible_but_direct_writes_are_denied(self):
        url = reverse('admin:locations_suburb_change', args=[self.suburb.pk])
        listing = self.client.get(reverse('admin:locations_suburb_changelist'))
        self.assertContains(listing, self.suburb.suburb_name)
        self.assertNotContains(listing, f'href="{url}"')
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {'postcode': '9999'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('admin:locations_suburb_add'), {}).status_code, 403)
        self.assertEqual(self.client.post(
            reverse('admin:locations_suburb_delete', args=[self.suburb.pk]), {'post': 'yes'},
        ).status_code, 403)
        self.suburb.refresh_from_db()
        self.assertEqual(self.suburb.postcode, '5000')

    def test_fuel_tampering_is_ignored_while_other_configuration_remains_editable(self):
        carrier = Carrier.objects.create(code='TEST')
        service = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        config = ClientCarrierConfig.objects.create(
            client=self.account, carrier_service=service, fuel_levy=Decimal('0.15'),
        )
        model_admin = admin.site._registry[ClientCarrierConfig]
        form_class = model_admin.get_form(self.request, config)
        data = {}
        for name, field in form_class.base_fields.items():
            value = field.prepare_value(getattr(config, name))
            if value is not None:
                data[name] = value
        data.update(fuel_levy='0.99', fuel_levy_source='MANUAL', ratecard='NEW-CARD')
        form = form_class(data, instance=config)
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        config.refresh_from_db()
        self.assertEqual(config.fuel_levy, Decimal('0.15'))
        self.assertEqual(config.fuel_levy_source, 'LEGACY_WORKBOOK')
        self.assertEqual(config.ratecard, 'NEW-CARD')
        fields = model_admin.get_fields(self.request, config)
        self.assertEqual(fields[fields.index('ratecard') + 1], 'fuel_levy')

    def test_original_rate_zone_and_global_stock_rows_have_no_admin_write_route(self):
        for model in (RateCardLine, ZoneSourceRow, GlobalStockSourceRow):
            with self.subTest(model=model.__name__):
                self.assertFalse(admin.site.is_registered(model))

    def test_existing_import_rows_and_customers_stay_protected(self):
        for model in (ProductSourceRow, StockSourceRow, Customer):
            with self.subTest(model=model.__name__):
                model_admin = admin.site._registry[model]
                self.assertFalse(model_admin.has_add_permission(self.request))
                self.assertFalse(model_admin.has_change_permission(self.request))
                self.assertFalse(model_admin.has_delete_permission(self.request))

    def test_manually_configured_origin_addresses_remain_editable(self):
        model_admin = admin.site._registry[FromAddress]
        self.assertTrue(model_admin.has_add_permission(self.request))
        self.assertTrue(model_admin.has_change_permission(self.request))
