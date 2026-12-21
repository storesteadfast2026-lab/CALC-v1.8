from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from apps.carriers.models import Carrier, CarrierService, ClientCarrierConfig
from apps.clients.models import Client, Customer, CustomerCarrierProfileAssignment
from apps.freight.services.calculator import FreightCalculatorService
from apps.freight.services.dtos import FreightLine, FreightRequest
from apps.freight.services.operational_ratecards import OperationalRateEngine
from apps.imports.services.ratecard_walk import COMPLETE, NO_QUOTE, PARTIAL


class OperationalRateEngineQuoteTests(SimpleTestCase):
    def setUp(self):
        self.engine = object.__new__(OperationalRateEngine)
        self.engine.sources = object()
        self.cfg = SimpleNamespace(
            carrier_service=SimpleNamespace(
                carrier=SimpleNamespace(code='TEAMEX'),
                service_code='ROAD',
            ),
            hand_unload_enabled=False,
        )
        self.request = SimpleNamespace(
            suburb='ACTON', state='ACT', postcode='2601',
        )
        self.consolidated = SimpleNamespace(
            weight_total_kg=Decimal('300.5'),
            cubic_total_m3=Decimal('2.687'),
            pallet_count=Decimal('1'),
            carton_count=Decimal('0'),
            tailgate=False,
        )

    @patch('apps.freight.services.operational_ratecards.walk_case')
    def test_partial_path_returns_confirmed_subtotal_with_warning(self, walk_case):
        partial = {
            'status': PARTIAL,
            'total': None,
            'known_subtotal': Decimal('455.09184000'),
            'reasons': [],
            'pending': [{
                'name': 'Disaster Levy S/Chg',
                'reason': 'ZONE_TYPE_NOT_IN_ZONES_CSV',
            }],
        }
        walk_case.return_value = partial

        result, warning = self.engine.quote(self.cfg, self.request, self.consolidated)

        self.assertIs(result, partial)
        self.assertEqual(warning['status'], 'PARTIAL')
        self.assertIn('provisional operational estimate', warning['message'])
        self.assertIn('Disaster Levy S/Chg', warning['message'])
        self.assertIn('ZONE_TYPE_NOT_IN_ZONES_CSV', warning['message'])
        self.assertNotIn('No automatic quote was produced', warning['message'])

    @patch('apps.freight.services.operational_ratecards.walk_case')
    def test_no_zone_remains_warning_only(self, walk_case):
        walk_case.return_value = {
            'status': NO_QUOTE,
            'total': None,
            'known_subtotal': None,
            'reasons': ['NO_ZONE'],
            'pending': [],
        }

        result, warning = self.engine.quote(self.cfg, self.request, self.consolidated)

        self.assertIsNone(result)
        self.assertEqual(warning['status'], 'NO_QUOTE')
        self.assertIn('NO_ZONE', warning['message'])
        self.assertIn('No automatic quote was produced', warning['message'])


class AssignedOperationalProfileTests(TestCase):
    @patch('apps.freight.services.operational_ratecards.walk_case')
    def test_shared_profile_uses_customer_master_code_only_while_assigned(self, walk_case):
        owner = Client.objects.create(code='STH', name='STH')
        borrower = Client.objects.create(code='BAB-CALC', name='BAB')
        customer = Customer.objects.create(code='BAB', name='BAB', linked_client=borrower, source_row_number=1)
        carrier = Carrier.objects.create(code='KTI', name='KTI', residential_fee=Decimal('12.35'))
        service = CarrierService.objects.create(carrier=carrier, service_code='GENERAL')
        ClientCarrierConfig.objects.create(
            client=owner, carrier_service=service, customer_code='STH', uprate=Decimal('0.20'),
        )
        request = FreightRequest(
            client_code=borrower.code, from_address_id=None, suburb='BANKSMEADOW',
            state='NSW', postcode='2019', tailgate=False, preselect_sku=False,
            lines=[FreightLine(None, Decimal('1'), 'P', Decimal('1'), Decimal('1'),
                               Decimal('1'), Decimal('156'), Decimal('1'))],
        )
        walk_case.return_value = {
            'status': COMPLETE, 'total': Decimal('51.00'),
            'zone': 'A', 'subzone': '', 'path': [79, 81],
        }

        def configure_engine(engine, client):
            engine.pair = (None, None) if client == owner else None
            engine.fuel_source = None
            engine.sources = object() if engine.pair else None

        calculator = FreightCalculatorService()
        with patch.object(OperationalRateEngine, '__init__', configure_engine):
            self.assertEqual(calculator.calculate(request), [])
            walk_case.assert_not_called()
            assignment = CustomerCarrierProfileAssignment.objects.create(
                customer=customer, profile_account=owner, carrier_service=service,
            )
            result, = calculator.calculate(request)
            self.assertEqual((result.carrier, result.service, result.estimate_ex_gst),
                             ('KTI', 'GENERAL', Decimal('61.20')))
            request.residential_fee = True
            residential, = calculator.calculate(request)
            self.assertEqual(residential.estimate_ex_gst - result.estimate_ex_gst, Decimal('12.35'))
            self.assertEqual(residential.details['residential_fee'], '12.35')
            self.assertEqual(walk_case.call_args.args[1].customer, 'BAB')
            assignment.delete()
            self.assertEqual(calculator.calculate(request), [])
