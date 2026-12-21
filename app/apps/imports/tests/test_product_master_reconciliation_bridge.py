"""A global Product Master can be compared only inside an authorised Client scope."""

import csv
from hashlib import sha256
from io import BytesIO, StringIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import xlrd
import xlwt

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.auth.models import Group
from django.db import IntegrityError, connection
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.authentication_gateway.models import CalculatorUserProfile
from apps.authentication_gateway.services import ADMINISTRATORS_GROUP
from apps.clients.models import Client, Customer
from apps.imports.models import (
    ExternalDataCorrectionMemory, ExternalDataFile, FtpImportSchedule, ProductCorrectionRound,
    ProductMaster, ProductMasterCorrection, ProductReconciliationDecision, ProductSourceRow,
)
from apps.products.models import Product
from apps.imports.services.product_reconciliation_apply import rollback_latest_product_apply


class ProductMasterReadOnlyBridgeTests(TestCase):
    def setUp(self):
        media = TemporaryDirectory()
        self.addCleanup(media.cleanup)
        settings = override_settings(MEDIA_ROOT=media.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.sth = Client.objects.create(code='STH', name='Steadfast')
        self.pon = Client.objects.create(code='PON', name='Pon Bike')
        self.sth_customer = Customer.objects.create(
            code='STH', name='Steadfast', linked_client=self.sth, source_row_number=1)
        self.pon_customer = Customer.objects.create(
            code='PON', name='Pon Bike', linked_client=self.pon, source_row_number=2)
        Customer.objects.create(code='ABC', name='Unlinked', source_row_number=3)
        Product.objects.create(client=self.sth, sku='A1', name='Old STH')
        Product.objects.create(client=self.pon, sku='A1', name='Old PON')
        data = b'example product master bytes'
        self.master = ProductMaster(
            original_filename='products.xls', sha256=sha256(data).hexdigest(),
            file_size_bytes=len(data), status='VALIDATED',
            validation_summary={'customer_counts': {'STH': 102, 'PON': 1, 'ABC': 1}},
        )
        self.master.original_file.save('products.xls', ContentFile(data), save=False)
        self.master.save()
        self.superuser = get_user_model().objects.create_superuser(
            'admin', 'admin@example.test', 'password')

    @staticmethod
    def workbook(*args, **kwargs):
        rows = [{'customer': 'STH', 'code': f'STH-{i}', 'name': f'STH item {i}',
                 '_row_number': i + 2} for i in range(101)]
        rows.extend([
            {'customer': 'STH', 'code': 'A1', 'name': 'New STH', '_row_number': 103},
            {'customer': 'PON', 'code': 'A1', 'name': 'New PON', '_row_number': 104},
            {'customer': 'ABC', 'code': 'A1', 'name': 'Unlinked', '_row_number': 105},
            {'customer': 'MISSING', 'code': 'A1', 'name': 'Unknown', '_row_number': 106},
            {'customer': '', 'code': 'A1', 'name': 'No Customer', '_row_number': 107},
        ])
        return SimpleNamespace(
            headers=['CUSTOMER', 'code', 'name'], records=rows, rejected_rows=[],
            source_format='XLS', worksheet='products', header_row=1, warnings=[],
        )

    def compare(self, client):
        return reverse('admin:imports_productmaster_compare', args=[self.master.pk, client.pk])

    def test_correction_validates_only_blocked_rows_for_the_selected_customer(self):
        self.client.force_login(self.superuser)
        correction = reverse('admin:imports_productmaster_correction', args=[self.master.pk, self.pon.pk])
        headers = [
            'CUSTOMER', 'code', 'name', 'description', 'category', 'length', 'width',
            'height', 'cubic', 'quantity', 'weight', 'pallet', 'comment', 'status',
        ]

        def workbook(*rows):
            book = xlwt.Workbook()
            sheet = book.add_sheet('products')
            for row_number, row in enumerate((headers, *rows)):
                for column, value in enumerate(row):
                    sheet.write(row_number, column, value)
            output = BytesIO()
            book.save(output)
            return output.getvalue()

        imported = ['PON', 'A1', 'Existing PON', '', 'TEST', 500, 400, 200, .04, 1, 5, 0, '', 'L']
        blocked = ['PON', 'B1', 'Blocked PON', '', 'TEST', 0, 0, 0, .04, 1, 5, 0, '', 'L']
        second = ['PON', 'B2', *blocked[2:]]
        other = ['STH', *blocked[1:]]
        master_data = workbook(imported, blocked, second, other)
        self.master.original_file.save('products.xls', ContentFile(master_data), save=False)
        self.master.sha256 = sha256(master_data).hexdigest()
        self.master.file_size_bytes = len(master_data)
        self.master.save()

        download = self.client.get(correction)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(download['Content-Disposition'], 'attachment; filename="products.xls"')
        with xlrd.open_workbook(file_contents=download.content) as downloaded:
            sheet = downloaded.sheet_by_name('products')
            self.assertEqual(sheet.row_values(0), headers)
            self.assertEqual(sheet.nrows, 3)
            self.assertEqual(sheet.row_values(1), blocked)

        corrected = [*blocked]
        corrected[2] = 'Corrected PON'
        corrected[5:8] = [500, 400, 200]
        corrected_second = ['PON', 'B2', *corrected[2:]]
        for extra in (imported, other):
            response = self.client.post(correction, {
                'original_file': SimpleUploadedFile('products.xls', workbook(corrected, corrected_second, extra)),
            }, follow=True)
            self.assertContains(response, 'only the currently blocked SKUs')
            self.assertFalse(ProductMasterCorrection.objects.exists())

        response = self.client.post(correction, {
            'original_file': SimpleUploadedFile('products.xls', workbook(corrected, corrected_second)),
        }, follow=True)
        self.assertRedirects(response, self.compare(self.pon), fetch_redirect_response=False)
        self.assertContains(response, '2 corrected rows. 0 products remain blocked.')
        self.assertContains(response, 'Corrected PON')
        self.assertContains(self.client.get(self.compare(self.sth)), 'Blocked PON')
        self.assertEqual(ProductMasterCorrection.objects.get().customer, self.pon_customer)
        self.assertEqual(ProductMaster.objects.count(), 1)
        self.assertEqual(Product.objects.get(client=self.pon, sku='A1').name, 'Old PON')
        self.assertEqual(Product.objects.count(), 2)

        schedule, _ = FtpImportSchedule.objects.get_or_create()
        centre_url = reverse('admin:imports_ftpimportschedule_change', args=[schedule.pk])

        def assert_status(status):
            response = self.client.get(centre_url)
            self.assertContains(response, status)
            self.assertEqual(response.context['recent_imports'], [{
                'uploaded_at': response.context['recent_imports'][0]['uploaded_at'],
                'customer': 'PON', 'filename': 'products.xls', 'source': 'Product correction',
                'rows_validated': 2, 'status': status, 'review_url': self.compare(self.pon),
            }])

        def apply(sku):
            selected = self.client.post(self.compare(self.pon), {'action': 'review', 'skus': [sku]})
            preview = self.client.get(selected['Location'])
            self.client.post(self.compare(self.pon), {
                'action': 'import', 'token': preview.context['preview_token'], 'confirmed': '1',
            })
            self.assertTrue(Product.objects.filter(client=self.pon, sku=sku).exists())

        assert_status('Validated · Pending application')
        apply('B1')
        assert_status('Partially applied (1 of 2)')
        apply('B2')
        assert_status('Applied')
        staging = ExternalDataFile.objects.latest('pk')
        rollback_latest_product_apply(staging.pk, actor=self.superuser)
        assert_status('Partially applied (1 of 2)')

    def test_customer_admin_opens_latest_validated_master_for_linked_account(self):
        self.client.force_login(self.superuser)
        master_fields = {
            'original_file': self.master.original_file.name,
            'original_filename': self.master.original_filename,
            'sha256': self.master.sha256,
            'file_size_bytes': self.master.file_size_bytes,
        }
        latest = ProductMaster.objects.create(status='VALIDATED', **master_fields)
        ProductMaster.objects.create(status='UPLOADED', **master_fields)

        detail = reverse('admin:clients_customer_change', args=[self.pon_customer.pk])
        changelist = reverse('admin:clients_customer_changelist')
        target = reverse('admin:imports_productmaster_compare', args=[latest.pk, self.pon.pk])
        link = f'<a href="{target}">Review Product Master</a>'
        self.assertContains(self.client.get(detail), link, html=True)
        customer_list = self.client.get(changelist, {'q': 'PON'})
        self.assertContains(customer_list, '>View Products</a>')
        self.assertContains(customer_list, f'<a href="{target}">Review Products</a>', html=True)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.workbook):
            comparison = self.client.get(target)
        self.assertEqual(comparison.context['summary']['source_rows'], 1)
        self.assertContains(comparison, 'New PON')
        self.assertNotContains(comparison, 'New STH')

        unlinked = reverse('admin:clients_customer_change', args=[Customer.objects.get(code='ABC').pk])
        self.assertNotContains(self.client.get(unlinked), 'Review Product Master')
        self.assertNotContains(self.client.get(changelist, {'q': 'ABC'}), 'Review Products')
        self.pon.quoting_enabled = False
        self.pon.save(update_fields=['quoting_enabled'])
        customer_list = self.client.get(changelist, {'q': 'PON'})
        self.assertContains(customer_list, '>PON</a>')
        self.assertNotContains(customer_list, 'Review Products')
        self.pon.quoting_enabled = True
        self.pon.save(update_fields=['quoting_enabled'])
        ProductMaster.objects.filter(status='VALIDATED').update(status='VALIDATION_FAILED')
        self.assertNotContains(self.client.get(detail), 'Review Product Master')
        self.assertNotContains(self.client.get(changelist, {'q': 'PON'}), 'Review Products')

    def test_superuser_sees_correct_client_and_late_rows_without_writes(self):
        self.client.force_login(self.superuser)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.workbook):
            for client, own, foreign in ((self.sth, 'New STH', 'New PON'),
                                         (self.pon, 'New PON', 'New STH')):
                result = self.client.get(self.compare(client) + '?status=DIFFERENT')
                self.assertEqual(result.status_code, 200)
                self.assertContains(result, own)
                self.assertNotContains(result, foreign)
                self.assertNotContains(result, 'Unlinked')
                self.assertNotContains(result, 'Unknown')
                self.assertNotContains(result, 'No Customer')
                if client == self.sth:
                    self.assertEqual(result.context['summary']['source_rows'], 102)
                    self.assertEqual(result.context['summary']['different'], 1)
                else:
                    self.assertEqual(result.context['summary']['source_rows'], 1)
                    self.assertEqual(result.context['summary']['different'], 1)
            self.assertEqual(self.client.post(self.compare(self.sth)).status_code, 405)
        self.assertEqual(Product.objects.count(), 2)
        for model in (ProductSourceRow, ExternalDataFile, ProductReconciliationDecision,
                      ExternalDataCorrectionMemory, ProductCorrectionRound):
            self.assertEqual(model.objects.count(), 0)
        self.assertEqual(Customer.objects.get(code='STH').linked_client_id, self.sth.pk)

    def test_selected_internal_user_cannot_cross_client_by_url(self):
        user = get_user_model().objects.create_user('selected', password='pw', is_staff=True)
        profile = CalculatorUserProfile.objects.create(
            user=user, role='INTERNAL_USER', client_scope='SELECTED_CLIENTS')
        profile.allowed_clients.add(self.sth)
        user.user_permissions.add(Permission.objects.get(codename='view_productsourcerow'))
        self.client.force_login(user)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.workbook) as reader:
            # The existing Admin middleware denies SELECTED_CLIENTS staff
            # even when they hold the row-view permission.
            self.assertEqual(self.client.get(self.compare(self.sth)).status_code, 403)
            self.assertEqual(self.client.get(self.compare(self.pon)).status_code, 403)
            reader.assert_not_called()
        self.assertEqual(ProductSourceRow.objects.count(), 0)
        self.assertEqual(ProductReconciliationDecision.objects.count(), 0)

    def test_approved_all_clients_administrator_can_compare_both(self):
        user = get_user_model().objects.create_user('all-admin', password='pw', is_staff=True)
        CalculatorUserProfile.objects.create(
            user=user, role='INTERNAL_USER', client_scope='ALL_CLIENTS')
        group = Group.objects.create(name=ADMINISTRATORS_GROUP)
        user.groups.add(group)
        user.user_permissions.add(Permission.objects.get(codename='view_productsourcerow'))
        self.client.force_login(user)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.workbook):
            self.assertEqual(self.client.get(self.compare(self.sth)).status_code, 200)
            self.assertEqual(self.client.get(self.compare(self.pon)).status_code, 200)

    def test_customer_user_scope_and_unlinked_customer_are_enforced(self):
        user = get_user_model().objects.create_user('pon-user', password='pw')
        CalculatorUserProfile.objects.create(
            user=user, role='CUSTOMER_USER', client=self.pon, client_scope='SINGLE_CLIENT')
        user.user_permissions.add(Permission.objects.get(codename='view_productsourcerow'))
        self.client.force_login(user)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.workbook) as reader:
            # Customer Users have no Django Admin access, including their own.
            self.assertNotEqual(self.client.get(self.compare(self.sth)).status_code, 200)
            self.assertNotEqual(self.client.get(self.compare(self.pon)).status_code, 200)
            reader.assert_not_called()
        self.client.force_login(self.superuser)
        self.pon_customer.linked_client = None
        self.pon_customer.save(update_fields=['linked_client'])
        self.assertEqual(self.client.get(self.compare(self.pon)).status_code, 404)

    def test_checksum_change_refuses_comparison(self):
        self.client.force_login(self.superuser)
        self.master.sha256 = '0' * 64
        self.master.save(update_fields=['sha256'])
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.workbook) as reader:
            self.assertEqual(self.client.get(self.compare(self.sth)).status_code, 404)
            reader.assert_not_called()

    def test_master_detail_links_only_linked_customers(self):
        self.client.force_login(self.superuser)
        result = self.client.get(reverse('admin:imports_productmaster_change', args=[self.master.pk]),
                                 {'section': 'compare'})
        self.assertContains(result, self.compare(self.sth))
        self.assertContains(result, self.compare(self.pon))
        self.assertNotContains(result, 'Compare ABC')

    @staticmethod
    def import_workbook(*args, **kwargs):
        def record(customer, sku, number, *, length=1200, pallet=1):
            return {'customer': customer, 'code': sku, 'name': f'{customer} {sku}',
                    'description': 'Imported from master', '_row_number': number,
                    'length': length, 'width': 800, 'height': 350, 'weight': 45,
                    'cubic': '0.336', 'pallet': pallet, 'status': 'L'}
        return SimpleNamespace(headers=['CUSTOMER', 'code'], records=[
            record('STH', 'NEW', 2), record('PON', 'NEW', 3),
            record('STH', 'INVALID', 4, length=-100),
            record('STH', 'NO_PALLET', 5, pallet=None),
            record('STH', 'A1', 6), record('ABC', 'OTHER', 7),
        ], rejected_rows=[], source_format='XLS', worksheet='products',
            header_row=1, warnings=[])

    def test_preview_import_apply_and_existing_rollback_are_client_scoped(self):
        self.client.force_login(self.superuser)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.import_workbook):
            review = self.client.get(self.compare(self.sth) + '?status=SOURCE_ONLY')
            self.assertEqual(review.status_code, 200)
            self.assertContains(review, 'Select all eligible')
            self.assertContains(review, 'Row 4')
            self.assertContains(review, 'Excluded from import')
            self.assertNotContains(review, 'PON NEW')
            selected = self.client.post(self.compare(self.sth), {'action': 'review', 'skus': ['NEW']})
            self.assertEqual(selected.status_code, 302)
            preview_url = selected['Location']
            preview = self.client.get(preview_url)
            self.assertEqual(preview.status_code, 200)
            self.assertContains(preview, '1200')
            self.assertContains(preview, '1.2')
            self.assertContains(preview, 'Preview import')
            self.assertFalse(Product.objects.filter(client=self.sth, sku='NEW').exists())
            self.assertFalse(ExternalDataFile.objects.exists())
            token = preview.context['preview_token']
            with CaptureQueriesContext(connection) as captured:
                apply = self.client.post(self.compare(self.sth), {
                    'action': 'import', 'token': token, 'confirmed': '1',
                })
            self.assertEqual(apply.status_code, 302)
            # PostgreSQL rejects FOR UPDATE against the nullable linked_client
            # side of a LEFT OUTER JOIN. The Customer lock must select only Customer.
            customer_locks = [query['sql'] for query in captured if
                              'FROM "clients_customer"' in query['sql'] and
                              '"clients_customer"."id" =' in query['sql']]
            self.assertTrue(customer_locks)
            self.assertTrue(all('JOIN' not in query for query in customer_locks))
            self.assertFalse([str(m) for m in __import__('django.contrib.messages', fromlist=['get_messages']).get_messages(apply.wsgi_request) if m.level >= 40])
            imported = Product.objects.get(client=self.sth, sku='NEW')
            self.assertTrue(imported.active)
            self.assertEqual(str(imported.length_m), '1.2000')
            self.assertEqual(imported.freight_type, 'P')
            self.assertFalse(Product.objects.filter(client=self.pon, sku='NEW').exists())
            self.assertEqual(Product.objects.get(client=self.pon, sku='A1').name, 'Old PON')
            staging = ExternalDataFile.objects.get()
            self.assertEqual(staging.client_id, self.sth.pk)
            self.assertEqual(staging.product_reconciliation_decisions.get().decision_status, 'APPLIED')
            self.assertEqual(staging.product_source_rows.get().customer_code, 'STH')
            self.assertEqual(staging.import_summary['product_reconciliation_apply_batches'][0]['changes'][0]['operation'], 'CREATE')
            rollback_latest_product_apply(staging.pk, actor=self.superuser)
            self.assertFalse(Product.objects.filter(client=self.sth, sku='NEW').exists())
            self.assertEqual(Product.objects.filter(client=self.pon, sku='A1').count(), 1)

    def test_post_rejects_wrong_customer_token_and_ineligible_selection(self):
        self.client.force_login(self.superuser)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.import_workbook):
            wrong = self.client.post(self.compare(self.sth), {'action': 'review', 'skus': ['INVALID']})
            self.assertEqual(wrong.status_code, 302)
            selected = self.client.post(self.compare(self.sth), {'action': 'review', 'skus': ['NEW']})
            token = self.client.get(selected['Location']).context['preview_token']
            self.assertEqual(self.client.post(self.compare(self.pon),
                                              {'action': 'import', 'token': token, 'confirmed': '1'}).status_code, 403)
            self.assertEqual(Product.objects.count(), 2)
            self.assertFalse(ExternalDataFile.objects.exists())

    def test_same_sku_in_two_customers_creates_distinct_products(self):
        self.client.force_login(self.superuser)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.import_workbook):
            for client in (self.sth, self.pon):
                selected = self.client.post(self.compare(client), {'action': 'review', 'skus': ['NEW']})
                token = self.client.get(selected['Location']).context['preview_token']
                self.assertEqual(self.client.post(self.compare(client),
                                                  {'action': 'import', 'token': token, 'confirmed': '1'}).status_code, 302)
        products = list(Product.objects.filter(sku='NEW').order_by('client__code'))
        self.assertEqual([product.client.code for product in products], ['PON', 'STH'])
        self.assertNotEqual(products[0].pk, products[1].pk)

    def test_preview_becomes_ineligible_if_product_is_created_before_apply(self):
        self.client.force_login(self.superuser)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.import_workbook):
            selected = self.client.post(self.compare(self.sth), {'action': 'review', 'skus': ['NEW']})
            token = self.client.get(selected['Location']).context['preview_token']
            Product.objects.create(client=self.sth, sku='NEW', name='Created separately')
            result = self.client.post(self.compare(self.sth), {'action': 'import', 'token': token, 'confirmed': '1'})
        self.assertEqual(result.status_code, 302)
        self.assertEqual(Product.objects.get(client=self.sth, sku='NEW').name, 'Created separately')
        self.assertFalse(ExternalDataFile.objects.exists())

    def test_applied_status_is_bound_to_matching_source_snapshot(self):
        self.client.force_login(self.superuser)
        from apps.imports.services.product_master import reconciliation_rows_for_customer
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.import_workbook):
            source = reconciliation_rows_for_customer(self.master, self.sth_customer, include_invalid=True)[0]
            prior = ExternalDataFile.objects.create(client=self.sth, file_type='PRODUCTS',
                                                     status='VALIDATED', original_filename='prior.xls')
            matching = next(row for row in source if row.product_code_normalized == 'A1')
            matching.pk = None
            matching.external_file = prior
            matching.save()
            ProductReconciliationDecision.objects.create(
                external_file=prior, product_code_normalized='A1', source_row_number=6,
                row_status='DIFFERENT', group_key='TEXT_ONLY',
                field_decisions={'name': 'OPERATIONAL'}, decision_status='APPLIED',
            )
            result = self.client.get(self.compare(self.sth) + '?status=DIFFERENT')
            self.assertContains(result, 'Open reconciliation')
            self.assertContains(result, 'Partially reviewed')
            matching.name = 'A different snapshot'
            matching.save(update_fields=['name'])
            result = self.client.get(self.compare(self.sth) + '?status=DIFFERENT')
            self.assertNotContains(result, 'Open reconciliation')
            self.assertContains(result, 'Needs review')

    @staticmethod
    def staged_workbook(*args, **kwargs):
        records = [
            {'customer': 'STH', 'code': f'B{index:03d}', 'name': f'Batch Product {index}',
             'description': 'Valid Product', '_row_number': index + 2,
             'length': 1200, 'width': 800, 'height': 350,
             'weight': 45, 'cubic': '0.336', 'pallet': 1, 'status': 'L'}
            for index in range(123)
        ]
        records.append({**records[0], 'customer': 'PON', '_row_number': 126})
        return SimpleNamespace(headers=['CUSTOMER', 'code'], records=records,
                               rejected_rows=[], source_format='XLS', worksheet='products',
                               header_row=1, warnings=[])

    def test_staged_preview_confirmation_apply_resume_and_batch_rollback(self):
        self.client.force_login(self.superuser)
        existing = list(Product.objects.order_by('pk').values())
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.staged_workbook):
            url = self.compare(self.sth)
            first = self.client.get(url + '?status=SOURCE_ONLY')
            self.assertEqual(first.context['summary']['source_only'], 123)
            self.assertEqual(first.context['summary']['operational_products'], 1)
            self.assertEqual(first.context['stage_eligible_count'], 50)
            self.assertContains(first, '123 eligible initially')
            review = self.client.post(url, {'action': 'review', 'select_all': '1',
                                            'page': first.context['page_obj'].number})
            preview = self.client.get(review['Location'])
            self.assertEqual(len(preview.context['preview_rows']), 50)
            html = preview.content.decode()
            self.assertIn('50 Products will be created', html)
            self.assertIn('0 existing Products will be updated', html)
            self.assertIn('0 Products will be deleted', html)
            self.assertIn('I reviewed these 50 proposed Products', html)
            self.assertIn('Import 50 new Products', html)
            self.assertEqual(html.count('<table class="recon-table">'), 1)
            self.assertLess(html.index('Import 50 new Products'),
                            html.index('<table class="recon-table">'))
            self.assertNotIn('No records match this filter', html)
            self.assertEqual(Product.objects.count(), 2)
            self.assertEqual(ExternalDataFile.objects.count(), 0)
            token1 = preview.context['preview_token']
            unconfirmed = self.client.post(url, {'action': 'import', 'token': token1})
            self.assertEqual(unconfirmed.status_code, 302)
            self.assertEqual(Product.objects.count(), 2)
            self.client.post(url, {'action': 'import', 'token': token1, 'confirmed': '1'})
            self.assertEqual(Product.objects.filter(client=self.sth).count(), 51)
            self.assertEqual(Product.objects.filter(client=self.pon).count(), 1)
            self.assertEqual(list(Product.objects.filter(pk__in=[p['id'] for p in existing])
                                  .order_by('pk').values()), existing)
            self.assertEqual(ExternalDataFile.objects.count(), 1)
            after_first = self.client.get(url + '?status=SOURCE_ONLY&page=3')
            self.assertEqual(after_first.context['summary']['source_only'], 73)
            self.assertEqual(after_first.context['summary']['operational_products'], 51)
            self.assertEqual(after_first.context['progress'],
                             {'initial': 123, 'imported': 50, 'remaining': 73})
            self.assertEqual(after_first.context['page_obj'].number, 2)
            next_page = self.client.get(url + '?status=SOURCE_ONLY')
            self.assertEqual(next_page.context['stage_eligible_count'], 50)
            self.assertEqual(next_page.context['page_obj'][0]['sku'], 'B050')
            # An interrupted session resumes from current Products, without a saved page cursor.
            self.client.logout()
            self.client.force_login(self.superuser)
            resumed = self.client.get(url + '?status=SOURCE_ONLY')
            self.assertContains(resumed, '123 eligible initially · 50 imported · 73 remaining')
            stage2 = self.client.post(url, {'action': 'review', 'select_all': '1', 'page': '1'})
            preview2 = self.client.get(stage2['Location'])
            self.assertEqual(preview2.context['preview_rows'][0]['sku'], 'B050')
            self.client.post(url, {'action': 'import', 'token': preview2.context['preview_token'],
                                   'confirmed': '1'})
            updated = self.client.get(url + '?status=SOURCE_ONLY')
            self.assertEqual(updated.context['summary']['source_only'], 23)
            self.assertEqual(updated.context['summary']['operational_products'], 101)
            self.assertEqual(updated.context['progress'],
                             {'initial': 123, 'imported': 100, 'remaining': 23})
            self.assertEqual(updated.context['page_obj'][0]['sku'], 'B100')
            replay = self.client.post(url, {'action': 'import', 'token': token1, 'confirmed': '1'})
            self.assertEqual(replay.status_code, 302)
            self.assertEqual(Product.objects.filter(client=self.sth).count(), 101)
            self.assertEqual(ExternalDataFile.objects.count(), 2)
            second_source = ExternalDataFile.objects.order_by('-pk').first()
            rollback_latest_product_apply(second_source.pk, actor=self.superuser)
            restored = self.client.get(url + '?status=SOURCE_ONLY')
            self.assertEqual(restored.context['summary']['source_only'], 73)
            self.assertEqual(restored.context['progress'],
                             {'initial': 123, 'imported': 50, 'remaining': 73})

    def test_global_preview_all_pages_apply_once_and_recalculate(self):
        self.client.force_login(self.superuser)
        url = self.compare(self.sth)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.staged_workbook):
            review = self.client.get(url + '?status=SOURCE_ONLY&page=3')
            self.assertContains(review, 'Preview all eligible remaining (123)')
            selected = self.client.post(url, {'action': 'review_all'})
            preview = self.client.get(selected['Location'])
            self.assertTrue(preview.context['preview_is_global'])
            self.assertEqual(len(preview.context['preview_rows']), 123)
            html = preview.content.decode()
            self.assertIn('123 Products will be created', html)
            self.assertIn('0 existing Products will be updated', html)
            self.assertIn('0 Products will be deleted', html)
            self.assertIn('0 Source-only excluded', html)
            self.assertIn('Import all 123 eligible Products', html)
            self.assertLess(html.index('Import all 123 eligible Products'),
                            html.index('<table class="recon-table">'))
            self.assertEqual(Product.objects.count(), 2)
            token = preview.context['preview_token']
            response = self.client.post(url, {'action': 'import', 'token': token, 'confirmed': '1'})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(Product.objects.filter(client=self.sth).count(), 124)
            self.assertEqual(Product.objects.filter(client=self.pon).count(), 1)
            self.assertEqual(ExternalDataFile.objects.count(), 1)
            source = ExternalDataFile.objects.get()
            self.assertEqual(len(source.import_summary['product_reconciliation_apply_batches'][0]['changes']), 123)
            updated = self.client.get(url + '?status=SOURCE_ONLY')
            self.assertEqual(updated.context['summary']['operational_products'], 124)
            self.assertEqual(updated.context['summary']['source_only'], 0)
            self.assertEqual(updated.context['eligible_count'], 0)
            self.assertEqual(updated.context['progress'],
                             {'initial': 123, 'imported': 123, 'remaining': 0})
            Product.objects.filter(client=self.sth).update(active=False)
            inactive = self.client.get(url)
            self.assertEqual(inactive.context['summary']['operational_products'], 0)
            self.assertEqual(inactive.context['summary']['source_only'], 0)
            self.assertEqual(inactive.context['progress'], updated.context['progress'])
            Product.objects.filter(client=self.sth).update(active=True)
            self.client.post(url, {'action': 'import', 'token': token, 'confirmed': '1'})
            self.assertEqual(Product.objects.filter(client=self.sth).count(), 124)
            self.assertEqual(ExternalDataFile.objects.count(), 1)
            rollback_latest_product_apply(source.pk, actor=self.superuser)
            self.assertEqual(Product.objects.filter(client=self.sth).count(), 1)
            restored = self.client.get(url + '?status=SOURCE_ONLY')
            self.assertEqual(restored.context['eligible_count'], 123)

    def test_global_excludes_ineligible_source_only_and_preserves_existing(self):
        self.client.force_login(self.superuser)
        url = self.compare(self.sth)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.import_workbook):
            selected = self.client.post(url, {'action': 'review_all'})
            preview = self.client.get(selected['Location'])
            self.assertEqual([row['sku'] for row in preview.context['preview_rows']], ['NEW'])
            self.assertContains(preview, '1 Source-only excluded from import')
            self.client.post(url, {'action': 'import', 'token': preview.context['preview_token'],
                                   'confirmed': '1'})
            updated = self.client.get(url + '?status=SOURCE_ONLY')
            self.assertEqual(updated.context['summary']['source_only'], 1)
            self.assertEqual(updated.context['eligible_count'], 0)
            self.assertEqual(updated.context['summary']['operational_products'], 2)
        self.assertFalse(Product.objects.filter(client=self.sth, sku='NO_PALLET').exists())
        self.assertFalse(Product.objects.filter(client=self.sth, sku='INVALID').exists())
        self.assertEqual(Product.objects.get(client=self.sth, sku='A1').name, 'Old STH')
        self.assertFalse(Product.objects.filter(client=self.pon, sku='NEW').exists())

    @staticmethod
    def zero_dimension_workbook(*args, **kwargs):
        return SimpleNamespace(headers=['CUSTOMER', 'code'], records=[
            {
                'customer': 'STH', 'code': 'ZERO-1', 'name': '=Zero dimensions',
                'description': 'Review only', '_row_number': 2,
                'length': 0, 'width': 0, 'height': 0, 'weight': 45,
                'cubic': '0.336', 'pallet': 1, 'status': 'L',
                'comment': '120 x 80 x 35 cm candidate; do not apply automatically',
            },
            {
                'customer': 'STH', 'code': 'ZERO-2', 'name': 'Second zero',
                'description': 'Review only', '_row_number': 3,
                'length': 0, 'width': 0, 'height': 0, 'weight': 25,
                'cubic': '0.11', 'pallet': 1, 'status': 'L', 'comment': '',
            },
        ], rejected_rows=[], source_format='XLS', worksheet='products',
            header_row=1, warnings=[])

    def test_blocked_new_product_summary_and_csv_are_read_only(self):
        self.client.force_login(self.superuser)
        url = self.compare(self.sth)
        with patch('apps.imports.services.product_master.read_product_file',
                   side_effect=self.zero_dimension_workbook):
            page = self.client.get(url + '?status=SOURCE_ONLY')
            exported = self.client.get(url + '?format=blocked_csv')

        self.assertContains(page, '2 new Product candidates excluded from import')
        self.assertContains(page, '2 · New Products require positive dimensions.')
        self.assertContains(page, 'Download blocked Product evidence CSV')
        self.assertEqual(page.context['blocked_source_only_count'], 2)
        self.assertEqual(exported['Content-Type'], 'text/csv; charset=utf-8')
        rows = list(csv.DictReader(StringIO(exported.content.decode('utf-8-sig'))))
        self.assertEqual([row['sku'] for row in rows], ['ZERO-1', 'ZERO-2'])
        self.assertEqual(rows[0]['name'], "'=Zero dimensions")
        self.assertEqual(rows[0]['product_master_sha256'], self.master.sha256)
        self.assertEqual(rows[0]['blocking_reasons'], 'New Products require positive dimensions.')
        self.assertEqual(Product.objects.filter(client=self.sth).count(), 1)
        self.assertFalse(ExternalDataFile.objects.exists())

    def test_global_selection_invalidated_by_concurrent_product(self):
        self.client.force_login(self.superuser)
        url = self.compare(self.sth)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.staged_workbook):
            selected = self.client.post(url, {'action': 'review_all'})
            token = self.client.get(selected['Location']).context['preview_token']
            Product.objects.create(client=self.sth, sku='B000', name='Created elsewhere')
            stale = self.client.get(selected['Location'])
            self.assertContains(stale, 'Return to Review; Import is disabled')
            self.assertNotContains(stale, 'Import all 122 eligible Products')
            response = self.client.post(url, {'action': 'import', 'token': token, 'confirmed': '1'})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(Product.objects.filter(client=self.sth).count(), 2)
            self.assertFalse(ExternalDataFile.objects.exists())

    def test_global_apply_rolls_back_entire_selection_on_failure(self):
        self.client.force_login(self.superuser)
        url = self.compare(self.sth)
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.staged_workbook):
            selected = self.client.post(url, {'action': 'review_all'})
            token = self.client.get(selected['Location']).context['preview_token']
            with patch('apps.imports.services.product_reconciliation_apply.remember_applied_product_decision',
                       side_effect=IntegrityError('forced failure')):
                response = self.client.post(url, {'action': 'import', 'token': token,
                                                  'confirmed': '1'})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(Product.objects.count(), 2)
            self.assertEqual(ExternalDataFile.objects.count(), 0)
            self.assertEqual(ProductSourceRow.objects.count(), 0)
            self.assertEqual(ProductReconciliationDecision.objects.count(), 0)

    def test_duplicate_links_and_exclusion_messages_are_rendered_once(self):
        self.client.force_login(self.superuser)
        from apps.imports.services.product_master import reconciliation_rows_for_customer
        with patch('apps.imports.services.product_master.read_product_file', side_effect=self.import_workbook):
            matching = next(row for row in reconciliation_rows_for_customer(
                self.master, self.sth_customer, include_invalid=True)[0]
                if row.product_code_normalized == 'A1')
            prior = ExternalDataFile.objects.create(client=self.sth, file_type='PRODUCTS',
                                                     status='VALIDATED', original_filename='prior.xls')
            matching.external_file = prior
            matching.save()
            response = self.client.get(self.compare(self.sth) + '?status=ALL')
            html = response.content.decode()
            self.assertEqual(html.count('>Open reconciliation</a>'), 1)
            self.assertEqual(html.count('Excluded from import:'), 1)
            self.assertNotIn('Different · open reconciliation', html)
            self.assertEqual(html.count('<h1>Product Master reconciliation comparison</h1>'), 1)
