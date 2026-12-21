from __future__ import annotations

import tempfile
from datetime import time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.authentication_gateway.models import InterfaceSettings
from apps.carriers.models import Carrier, CarrierService, ClientCarrierConfig
from apps.clients.models import Client, Customer
from apps.freight.services.operational_ratecards import OperationalRateEngine
from apps.imports.models import (
    ExternalDataFile,
    FtpImportConfiguration,
    FtpImportSchedule,
    ProductSourceRow,
    StockMaster,
)
from apps.imports.services.ftp_automation import (
    process_due_ftp_configurations,
    process_ftp_configuration,
)
from apps.imports.services.fuel import get_active_fuel_file, lookup_fuel_rate
from apps.imports.services.ratecard_operational import get_operational_pair, get_shared_ftp_operational_pair
from apps.imports.tests.test_rate_source_load import RATES_V1, RATES_V2, ZONES_V1
from apps.imports.tests.test_ratecard_operational import valid_report
from apps.locations.models import Suburb
from apps.products.models import Product


class FtpImportAutomationTests(TestCase):
    def setUp(self):
        self.client_obj = Client.objects.create(
            code='STH',
            name='Stenhoj Australia',
            active=True,
        )
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'uploaded_data'
        self.media = Path(self.temp.name) / 'media'
        self.root.mkdir()
        self.media.mkdir()
        settings_override = override_settings(
            FTP_UPLOADED_DATA_DIR=str(self.root),
            MEDIA_ROOT=str(self.media),
        )
        settings_override.enable()
        self.addCleanup(settings_override.disable)
        self.schedule, _ = FtpImportSchedule.objects.get_or_create()
        self.schedule.active = True
        self.schedule.run_time = time(0, 0)
        self.schedule.monday = True
        self.schedule.tuesday = True
        self.schedule.wednesday = True
        self.schedule.thursday = True
        self.schedule.friday = True
        self.schedule.saturday = True
        self.schedule.sunday = True
        self.schedule.retry_minutes = 15
        self.schedule.save()

    def _configuration(self, **overrides):
        values = {
            'client': self.client_obj,
            'file_type': 'PRODUCTS',
            'filename': 'products.xls',
            'minimum_file_age_seconds': 0,
            'active': True,
        }
        values.update(overrides)
        return FtpImportConfiguration.objects.create(**values)

    def test_manual_run_registers_snapshot_without_operational_import(self):
        (self.root / 'products.xls').write_bytes(b'current-product-master')
        configuration = self._configuration()

        result = process_ftp_configuration(configuration.pk, trigger='MANUAL')

        configuration.refresh_from_db()
        self.assertEqual(result['status'], 'NEW_SNAPSHOT')
        self.assertEqual(configuration.last_status, 'NEW_SNAPSHOT')
        self.assertIsNotNone(configuration.last_snapshot_id)
        self.assertEqual(ExternalDataFile.objects.count(), 1)
        self.assertEqual(ProductSourceRow.objects.count(), 0)
        self.assertTrue(
            AuditEvent.objects.filter(
                event_type='FTP_SCHEDULED_FILE_REGISTERED',
                client=self.client_obj,
            ).exists()
        )

    def test_automatic_run_waits_until_configured_time(self):
        (self.root / 'products.xls').write_bytes(b'current-product-master')
        configuration = self._configuration()
        self.schedule.run_time = time(23, 59)
        self.schedule.save(update_fields=['run_time', 'updated_at'])
        local_date = timezone.localdate()
        before_schedule = timezone.make_aware(
            timezone.datetime.combine(local_date, time(12, 0)),
            timezone.get_current_timezone(),
        )

        summary = process_due_ftp_configurations(now=before_schedule)

        configuration.refresh_from_db()
        self.assertEqual(summary['processed'], 0)
        self.assertEqual(summary['skipped'], 1)
        self.assertEqual(configuration.last_status, 'NEVER')

    def _next_morning(self):
        day = timezone.localdate() + timedelta(days=1)
        return timezone.make_aware(timezone.datetime.combine(day, time(8, 0)))

    def test_same_day_postcode_replacement_applies_only_after_validation(self):
        configuration = self._configuration(file_type='SUBURBS', filename='postcodes.csv')
        source = self.root / configuration.filename
        header = b'index,suburb,state,postcode\n'
        now = self._next_morning()
        source.write_bytes(header + b'ACTONACT2601,ACTON,ACT,2601\n')
        self.assertEqual(process_due_ftp_configurations(now=now)['applied'], 1)
        configuration.refresh_from_db()
        first_snapshot = configuration.last_snapshot
        self.assertEqual(first_snapshot.status, 'ACTIVE')
        self.assertTrue(Suburb.objects.filter(suburb_name='ACTON', postcode='2601').exists())

        source.write_bytes(header + b'INVALID,BURONGA,NSW,2739\n')
        self.assertEqual(process_due_ftp_configurations(now=now + timedelta(minutes=5))['processed'], 0)
        self.assertEqual(process_due_ftp_configurations(now=now + timedelta(minutes=15))['errors'], 1)
        configuration.refresh_from_db()
        first_snapshot.refresh_from_db()
        self.assertIn('index mismatch', configuration.last_message)
        self.assertEqual(first_snapshot.status, 'ACTIVE')
        self.assertFalse(Suburb.objects.filter(suburb_name='BURONGA').exists())

        source.write_bytes(header + b'BURONGANSW2739,BURONGA,NSW,2739\n')
        self.assertEqual(process_due_ftp_configurations(now=now + timedelta(minutes=30))['applied'], 1)
        configuration.refresh_from_db()
        self.assertEqual(configuration.last_snapshot.status, 'ACTIVE')
        self.assertEqual(Suburb.objects.filter(suburb_name__in=['ACTON', 'BURONGA']).count(), 2)

    @patch('apps.imports.services.global_stock_master.read_product_file')
    def test_invalid_stock_replacement_keeps_previous_inventory(self, reader):
        configuration = self._configuration(file_type='STOCK', filename='stock.xls')
        source = self.root / configuration.filename
        row = {'customer': 'STH', 'product': 'SKU', 'quantity': 2, '_row_number': 2}
        workbook = SimpleNamespace(
            headers=['customer', 'product', 'quantity'], records=[row], rejected_rows=[],
            source_format='XLS', worksheet='Stock', header_row=1, warnings=[],
        )
        reader.return_value = workbook
        now = self._next_morning()
        source.write_bytes(b'first-stock')
        self.assertEqual(process_due_ftp_configurations(now=now)['applied'], 1)
        current = StockMaster.objects.get(status='VALIDATED')

        workbook.records = [row, {**row, 'quantity': 'bad', '_row_number': 3}]
        source.write_bytes(b'invalid-stock')
        self.assertEqual(process_due_ftp_configurations(now=now + timedelta(minutes=15))['errors'], 1)
        self.assertEqual(StockMaster.objects.get(status='VALIDATED'), current)
        configuration.refresh_from_db()
        self.assertIn('invalid row', configuration.last_message)

    @patch('apps.imports.services.ftp_apply.validate_sources', return_value=valid_report())
    @patch('apps.imports.services.product_master.read_product_file')
    def test_products_add_safe_skus_but_keep_catalogue_when_review_is_required(self, reader, validate_sources):
        Customer.objects.create(code='STH', name='STH', linked_client=self.client_obj, source_row_number=1)
        second_client = Client.objects.create(code='BAB', name='Base Bikes', active=True)
        Customer.objects.create(code='BAB', name='Base Bikes', linked_client=second_client, source_row_number=2)
        configuration = self._configuration()
        self._configuration(client=second_client)
        source = self.root / configuration.filename
        row = {'customer': 'STH', 'code': 'FIRST', 'name': 'First', '_row_number': 2,
               'length': 1200, 'width': 800, 'height': 350, 'weight': 45,
               'cubic': '0.336', 'pallet': 1, 'status': 'L'}
        workbook = SimpleNamespace(
            headers=['CUSTOMER', 'code'], records=[row], rejected_rows=[],
            source_format='XLS', worksheet='products', header_row=1, warnings=[],
        )
        workbook.records.append({**row, 'customer': 'BAB', 'code': 'BAB-FIRST', '_row_number': 3})
        reader.return_value = workbook
        now = self._next_morning()
        source.write_bytes(b'first-products')
        self.assertEqual(process_due_ftp_configurations(now=now)['applied'], 1)
        self.assertTrue(Product.objects.filter(client=self.client_obj, sku='FIRST').exists())
        self.assertTrue(Product.objects.filter(client=second_client, sku='BAB-FIRST').exists())
        self.assertFalse(Product.objects.filter(client=second_client, sku='FIRST').exists())
        self.assertEqual(ExternalDataFile.objects.filter(file_type='PRODUCTS', source_method='FTP_DROP').count(), 1)

        InterfaceSettings.objects.update_or_create(pk=1, defaults={'customer_service_messages': {
            'ftp_report_recipient': 'operations@example.com',
            'ftp_report_message': 'Please review the FTP import.',
        }})
        self._configuration(file_type='STOCK', filename='stock.xls')
        self._configuration(file_type='FUEL', filename='fuel.xls')
        self._configuration(file_type='SUBURBS', filename='postcodes.csv')
        carrier = Carrier.objects.create(code='TEAMEX', name='Team')
        service = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        ClientCarrierConfig.objects.create(client=self.client_obj, carrier_service=service, ratecard='1115')
        self._configuration(file_type='RATES', filename='rates_all.xls')
        self._configuration(file_type='ZONES', filename='zones.csv')
        (self.root / 'fuel.xls').write_bytes(b'invalid fuel content')
        (self.root / 'postcodes.csv').write_bytes(b'index,suburb,state,postcode\nACTONACT2601,ACTON,ACT,2601\n')
        (self.root / 'rates_all.xls').write_bytes(RATES_V1)
        (self.root / 'zones.csv').write_bytes(ZONES_V1)
        workbook.records = [
            row,
            {**row, 'code': 'SECOND', '_row_number': 3},
            {**row, 'code': 'MISSING-PALLET', 'pallet': None, '_row_number': 4},
            {**row, 'customer': 'BAB', 'code': 'BAB-SECOND', '_row_number': 5},
            {**row, 'customer': 'BAB', 'code': 'BAB-BAD-WEIGHT', 'weight': 'invalid', '_row_number': 6},
            {**row, 'customer': 'BAB', 'code': 'BAB-BAD-WEIGHT', '_row_number': 7},
            {**row, 'customer': 'BAB', 'code': 'BAB-FIRST', 'name': 'Changed', '_row_number': 8},
        ]
        source.write_bytes(b'products-requiring-review')
        with self.captureOnCommitCallbacks(execute=True):
            result = process_due_ftp_configurations(now=now + timedelta(minutes=15))
        self.assertEqual(result['errors'], 1)
        self.assertEqual(result['waiting'], 1)
        self.assertEqual(result['applied'], 3)
        validate_sources.assert_called_once()
        self.assertCountEqual(Product.objects.filter(client=self.client_obj).values_list('sku', flat=True),
                              ['FIRST', 'SECOND'])
        self.assertCountEqual(Product.objects.filter(client=second_client).values_list('sku', flat=True),
                              ['BAB-FIRST', 'BAB-SECOND'])
        self.assertEqual(Product.objects.get(client=second_client, sku='BAB-FIRST').name, 'First')
        configuration.refresh_from_db()
        snapshot = configuration.last_snapshot
        self.assertEqual(snapshot.import_summary['products_added'], 2)
        self.assertIn('MISSING-PALLET', configuration.last_message)
        self.assertIn('Source rows: 6', configuration.last_message)
        self.assertIn('BAB-FIRST', configuration.last_message)
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.to, ['operations@example.com'])
        self.assertTrue(email.body.startswith('Please review the FTP import.'))
        self.assertIn('products.xls — OK (with items to review)\nNew products imported: 2', email.body)
        self.assertIn('STH\nImported (1): SECOND\nAlready current: 1\nProducts to review: 1\n- MISSING-PALLET:', email.body)
        self.assertIn('BAB\nImported (1): BAB-SECOND', email.body)
        self.assertIn('- BAB-FIRST: Differs from the product currently in use (name).', email.body)
        self.assertIn('- BAB-BAD-WEIGHT (row 6):', email.body)
        self.assertIn('stock.xls — Waiting\nFile not found: stock.xls.', email.body)
        self.assertIn('fuel.xls — Failed\nFuel file fuel.xls was rejected.', email.body)
        self.assertIn('postcodes.csv — OK (processed)\nPostcodes added: 1', email.body)
        self.assertIn('rates_all.xls — OK (processed)\nRows loaded:', email.body)
        self.assertIn('zones.csv — OK (processed)\nRows loaded:', email.body)
        self.assertIn('No records from this file were applied.', email.body)

        with self.captureOnCommitCallbacks(execute=True):
            result = process_due_ftp_configurations(now=now + timedelta(minutes=30))
        self.assertEqual(result['errors'], 1)
        self.assertEqual(result['applied'], 0)
        self.assertEqual(Product.objects.count(), 4)
        self.assertEqual(ExternalDataFile.objects.filter(file_type='PRODUCTS', source_method='FTP_DROP').count(), 2)
        self.assertEqual(len(mail.outbox), 1)

        workbook.records = [workbook.records[2], workbook.records[4]]
        source.write_bytes(b'products-all-require-review')
        with self.captureOnCommitCallbacks(execute=True):
            result = process_due_ftp_configurations(now=now + timedelta(minutes=45))
        self.assertEqual(result['errors'], 1)
        self.assertEqual(result['applied'], 0)
        self.assertEqual(Product.objects.count(), 4)
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn('STH\nImported (0): None\nAlready current: 0\nProducts to review: 1\n- MISSING-PALLET:',
                      mail.outbox[1].body)
        self.assertIn('rates_all.xls — OK (unchanged)', mail.outbox[1].body)
        configuration.refresh_from_db()
        self.assertEqual(configuration.last_status, 'NEW_SNAPSHOT')
        self.assertEqual(configuration.last_snapshot.import_summary['products_added'], 0)
        self.assertEqual(len(configuration.last_snapshot.import_summary['customer_review']), 2)

    @patch('apps.imports.services.ftp_apply.validate_sources')
    def test_rates_and_zones_reject_invalid_replacement_as_a_pair(self, validate_sources):
        validate_sources.return_value = valid_report()
        carrier = Carrier.objects.create(code='TEAMEX', name='Team')
        service = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        ClientCarrierConfig.objects.create(client=self.client_obj, carrier_service=service, ratecard='1115')
        self._configuration(file_type='RATES', filename='rates_all.xls')
        self._configuration(file_type='ZONES', filename='zones.csv')
        rates = self.root / 'rates_all.xls'
        zones = self.root / 'zones.csv'
        rates.write_bytes(RATES_V1)
        zones.write_bytes(ZONES_V1)
        now = self._next_morning()
        self.assertEqual(process_due_ftp_configurations(now=now)['applied'], 1)
        first_pair = get_operational_pair(self.client_obj)
        self.assertIsNotNone(first_pair)
        self.assertEqual(get_shared_ftp_operational_pair(), first_pair)
        validate_sources.assert_called_once()

        borrower = Client.objects.create(code='BAB', name='Base Bikes', active=True)
        self._configuration(file_type='FUEL', filename='fuel.csv')
        (self.root / 'fuel.csv').write_bytes(
            b'rate_no,carrier,name,surcharge,type\n'
            b'1115,TEAMEX,Team Fuel,38,PRICE\n'
            b'1420,TFMX,TFM Fuel,39,PRICE\n'
        )
        self.assertEqual(process_due_ftp_configurations(now=now)['fuel_activated'], 1)
        engine = OperationalRateEngine(borrower)
        self.assertTrue(engine.uses_shared_pair)
        self.assertEqual(engine.pair, first_pair)
        self.assertEqual(engine.fuel_source, get_active_fuel_file(self.client_obj))
        self.assertEqual(lookup_fuel_rate(engine.sources.fuel, '1115', 'TEAMEX'), Decimal('0.38'))
        self.assertEqual(lookup_fuel_rate(engine.sources.fuel, '1420', 'TFMX'), Decimal('0.39'))
        self.assertIsNone(lookup_fuel_rate(engine.sources.fuel, '1115', 'TFMX'))

        rates.write_bytes(RATES_V2)
        zones.write_bytes(b'invalid zones')
        self.assertEqual(process_due_ftp_configurations(now=now + timedelta(minutes=15))['errors'], 2)
        self.assertEqual(get_operational_pair(self.client_obj), first_pair)

        zones.write_bytes(ZONES_V1)
        self.assertEqual(process_due_ftp_configurations(now=now + timedelta(minutes=30))['applied'], 1)
        current_rates, current_zones = get_operational_pair(self.client_obj)
        self.assertNotEqual(current_rates, first_pair[0])
        self.assertEqual(current_zones, first_pair[1])

    def test_scheduled_fuel_activates_valid_replacements_and_preserves_rates_on_error(self):
        configuration = self._configuration(file_type='FUEL', filename='fuel.csv')
        carrier = Carrier.objects.create(code='TEAMEX', name='Team Global Express')
        service = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        carrier_config = ClientCarrierConfig.objects.create(
            client=self.client_obj,
            carrier_service=service,
            ratecard='1420',
            fuel_levy=Decimal('0.08'),
        )
        second_client = Client.objects.create(code='BAB', name='Base Bikes', active=True)
        self._configuration(client=second_client, file_type='FUEL', filename='fuel.csv')
        second_config = ClientCarrierConfig.objects.create(
            client=second_client, carrier_service=service, ratecard='1115', fuel_levy=Decimal('0.11'),
        )
        source = self.root / 'fuel.csv'
        header = b'rate_no,carrier,name,surcharge,type\n'
        day = timezone.localdate() + timedelta(days=1)
        now = timezone.make_aware(timezone.datetime.combine(day, time(8, 0)))
        interval = timedelta(minutes=self.schedule.retry_minutes)

        source.write_bytes(header + b'1420,TEAMEX,Team Fuel,42.90,PRICE\n1115,TEAMEX,Team Fuel,38,PRICE\n')
        manual = process_ftp_configuration(configuration.pk, trigger='MANUAL', now=now)
        first_file = ExternalDataFile.objects.get(pk=manual['external_file_id'])
        self.assertEqual(first_file.status, 'UPLOADED')

        first = process_due_ftp_configurations(now=now + interval)
        self.assertEqual(first['fuel_activated'], 1)
        self.assertEqual(first['new_snapshots'], 0)
        carrier_config.refresh_from_db()
        first_file.refresh_from_db()
        self.assertEqual(carrier_config.fuel_levy, Decimal('0.429'))
        self.assertEqual(carrier_config.fuel_data_file_id, first_file.pk)
        self.assertEqual(first_file.status, 'ACTIVE')
        second_config.refresh_from_db()
        self.assertEqual(second_config.fuel_levy, Decimal('0.38'))
        self.assertEqual(second_config.fuel_data_file_id, first_file.pk)
        self.assertEqual(get_active_fuel_file(second_client), first_file)

        source.write_bytes(
            header + b'1420,TEAMEX,Team Fuel,32.10,PRICE\n1420,OTHER,Other Fuel,30.00,PRICE\n'
        )
        rejected = process_due_ftp_configurations(now=now + 2 * interval)
        self.assertEqual(rejected['errors'], 1)
        self.assertEqual(rejected['fuel_activated'], 0)
        configuration.refresh_from_db()
        carrier_config.refresh_from_db()
        first_file.refresh_from_db()
        self.assertEqual(configuration.last_status, 'ERROR')
        self.assertEqual(configuration.last_snapshot.status, 'VALIDATION_FAILED')
        self.assertIn('Current fuel rates were kept.', configuration.last_message)
        self.assertTrue(configuration.last_snapshot.error_message)
        self.assertEqual(carrier_config.fuel_levy, Decimal('0.429'))
        self.assertEqual(carrier_config.fuel_data_file_id, first_file.pk)
        self.assertEqual(first_file.status, 'ACTIVE')
        self.assertTrue(AuditEvent.objects.filter(
            event_type='FTP_SCHEDULED_FILE_ERROR', external_file=configuration.last_snapshot,
        ).exists())

        source.write_bytes(header + b'1420,TEAMEX,Team Fuel,32.10,PRICE\n')
        corrected = process_due_ftp_configurations(now=now + 3 * interval)
        self.assertEqual(corrected['fuel_activated'], 1)
        configuration.refresh_from_db()
        carrier_config.refresh_from_db()
        first_file.refresh_from_db()
        self.assertEqual(carrier_config.fuel_levy, Decimal('0.321'))
        self.assertEqual(carrier_config.fuel_data_file_id, configuration.last_snapshot_id)
        self.assertEqual(configuration.last_snapshot.status, 'ACTIVE')
        self.assertEqual(first_file.status, 'ARCHIVED')

        repeat = process_due_ftp_configurations(now=now + 4 * interval)
        self.assertEqual(repeat['fuel_activated'], 0)
        self.assertEqual(repeat['unchanged'], 1)
        self.assertEqual(ExternalDataFile.objects.count(), 3)

    def test_inactive_configuration_is_not_processed_by_scheduler(self):
        (self.root / 'products.xls').write_bytes(b'current-product-master')
        self._configuration(active=False)

        summary = process_due_ftp_configurations()

        self.assertEqual(summary['configured'], 0)
        self.assertEqual(ExternalDataFile.objects.count(), 0)

    def test_missing_file_waits_and_respects_retry_interval(self):
        configuration = self._configuration()
        now = timezone.now()

        first = process_due_ftp_configurations(now=now)
        too_soon = process_due_ftp_configurations(now=now + timedelta(minutes=5))
        retry = process_due_ftp_configurations(now=now + timedelta(minutes=16))

        self.assertEqual(first['waiting'], 1)
        self.assertEqual(too_soon['processed'], 0)
        self.assertEqual(retry['waiting'], 1)
        configuration.refresh_from_db()
        self.assertEqual(configuration.last_status, 'WAITING')
        self.assertEqual(
            configuration.last_message,
            'File not found: products.xls. Upload the completed file to the FTP inbox '
            'using this exact filename.',
        )
        event = AuditEvent.objects.filter(
            event_type='FTP_SCHEDULED_FILE_WAITING',
        ).latest('created_at')
        self.assertEqual(event.message, configuration.last_message)

    def test_changed_file_creates_new_snapshot_on_next_day(self):
        source = self.root / 'products.xls'
        source.write_bytes(b'product-master-day-one')
        self._configuration()
        now = timezone.now()
        process_due_ftp_configurations(now=now)
        source.write_bytes(b'product-master-day-two')

        summary = process_due_ftp_configurations(now=now + timedelta(days=1))

        self.assertEqual(summary['new_snapshots'], 1)
        self.assertEqual(ExternalDataFile.objects.count(), 2)

    def test_shared_schedule_skips_disabled_weekday(self):
        (self.root / 'products.xls').write_bytes(b'current-product-master')
        self._configuration()
        now = timezone.now()
        day_field = (
            'monday', 'tuesday', 'wednesday', 'thursday',
            'friday', 'saturday', 'sunday',
        )[timezone.localtime(now).weekday()]
        setattr(self.schedule, day_field, False)
        self.schedule.save(update_fields=[day_field, 'updated_at'])

        summary = process_due_ftp_configurations(now=now)

        self.assertEqual(summary['processed'], 0)
        self.assertEqual(summary['skipped'], 1)
        self.assertEqual(ExternalDataFile.objects.count(), 0)

    @patch('apps.imports.services.ftp_automation._read_configured_source')
    def test_shared_run_reads_each_of_the_six_types_once(self, read_source):
        from apps.imports.services.ftp_automation import FtpSourceWaiting
        read_source.side_effect = FtpSourceWaiting('Missing test file')
        second_client = Client.objects.create(code='TWO', name='Second', active=True)
        files = {
            'PRODUCTS': 'products.xls',
            'STOCK': 'stock.xls',
            'FUEL': 'fuel.xls',
            'SUBURBS': 'postcodes.xls',
            'RATES': 'rates_all.xls',
            'ZONES': 'zones.csv',
        }
        for file_type, filename in files.items():
            self._configuration(file_type=file_type, filename=filename)
            self._configuration(client=second_client, file_type=file_type, filename=filename)

        summary = process_due_ftp_configurations(now=self._next_morning())

        self.assertEqual(summary['configured'], 6)
        self.assertCountEqual(
            [call.args[0].filename for call in read_source.call_args_list], files.values(),
        )

    def test_configuration_rejects_paths_outside_uploaded_data_root(self):
        configuration = FtpImportConfiguration(
            client=self.client_obj,
            file_type='PRODUCTS',
            filename='../products.xls',
        )

        with self.assertRaises(ValidationError):
            configuration.full_clean()
