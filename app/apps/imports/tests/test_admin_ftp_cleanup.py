from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.clients.models import Client
from apps.products.models import Product, ProductKitComponent


class FtpCleanupAccessTests(TestCase):
    def test_staff_cannot_open_cleanup(self):
        staff = get_user_model().objects.create_user(username="cleanup-staff", is_staff=True)
        self.client.force_login(staff)

        response = self.client.get(reverse("admin:imports_ftpimportschedule_cleanup"))

        self.assertEqual(response.status_code, 403)


class FtpProductCleanupTests(TestCase):
    def setUp(self):
        admin = get_user_model().objects.create_user(username="cleanup-admin", is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        self.target = Client.objects.create(code="BAB", name="Base Bikes", active=True, quoting_enabled=False)
        self.other = Client.objects.create(code="STH", name="Nexion Oceania", active=True)
        Product.objects.create(client=self.target, sku="SAME-SKU")
        Product.objects.create(client=self.target, sku="INACTIVE-SKU", active=False)
        self.kept = Product.objects.create(client=self.other, sku="SAME-SKU")
        self.url = reverse("admin:imports_ftpimportschedule_cleanup")

    def preview(self):
        return self.client.post(self.url, {"action": "preview", "client": self.target.pk})

    def confirm(self, token, confirmation="DELETE BAB", target=None):
        return self.client.post(self.url, {
            "action": "delete",
            "client": (target or self.target).pk,
            "preview_token": token,
            "confirmation": confirmation,
        })

    def test_confirmed_cleanup_removes_only_selected_customers_products_without_replacement(self):
        response = self.preview()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["preview"]["count"], 2)
        self.assertEqual(response.context["preview"]["active_count"], 1)
        self.assertEqual(Product.objects.filter(client=self.target).count(), 2)
        self.assertNotContains(response, "Replacement Product Master")
        self.assertContains(response, "upload the new catalogue via FTP")
        self.assertContains(response, "Delete customer products")
        for key in ("stock", "fuel", "suburbs", "rates", "zones"):
            self.assertNotContains(response, reverse("admin:imports_ftpimportschedule_file_status", args=[key]))
        token = response.context["preview"]["token"]

        response = self.confirm(token, "DELETE STH")
        self.assertContains(response, "Enter the confirmation exactly as shown.")
        self.assertEqual(Product.objects.filter(client=self.target).count(), 2)

        response = self.confirm(token)
        self.assertRedirects(response, self.url)
        self.assertFalse(Product.objects.filter(client=self.target).exists())
        self.assertTrue(Product.objects.filter(pk=self.kept.pk).exists())
        self.assertTrue(Client.objects.filter(pk=self.target.pk).exists())

        response = self.client.get(self.url)
        self.assertNotContains(response, str(self.target))
        self.assertContains(response, str(self.other))

        Product.objects.create(client=self.target, sku="RETURNED-SKU", active=False)
        self.assertContains(self.client.get(self.url), str(self.target))

    def test_preview_fixes_the_customer_until_starting_a_new_preview(self):
        response = self.preview()

        self.assertNotContains(response, '<select name="client"')
        self.assertContains(response, f'<strong>{self.target}</strong>', html=True)
        self.assertContains(response, '<strong>DELETE BAB</strong>', html=True)
        self.assertContains(response, f'<a href="{self.url}">Change customer</a>', html=True)

        response = self.client.get(self.url)

        self.assertContains(response, '<select name="client"')
        self.assertNotContains(response, "Cleanup preview")

    def test_confirmation_checks_the_same_customer_and_current_catalogue(self):
        token = self.preview().context["preview"]["token"]

        response = self.confirm(token, "DELETE STH", target=self.other)
        self.assertContains(response, "The customer or catalogue changed.")
        self.assertTrue(Product.objects.filter(pk=self.kept.pk).exists())

        Product.objects.create(client=self.target, sku="ADDED-AFTER-PREVIEW")
        response = self.confirm(token)
        self.assertContains(response, "The customer or catalogue changed.")
        self.assertEqual(Product.objects.filter(client=self.target).count(), 3)

    def test_kit_references_block_cleanup(self):
        ProductKitComponent.objects.create(
            client=self.target, parent_sku="KIT", component_sku="SAME-SKU", quantity=1,
        )

        response = self.preview()

        self.assertContains(response, "kit component records refer to these SKUs")
        self.assertNotContains(response, "Delete customer products")
        self.assertEqual(Product.objects.filter(client=self.target).count(), 2)
