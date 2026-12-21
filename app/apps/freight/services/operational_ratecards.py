"""Operational STH quoting from the explicitly activated Rates/Zones pair."""
from functools import lru_cache

from apps.imports.models import ExternalDataFile, RateCardLine, ZoneSourceRow
from apps.imports.services.fuel import active_fuel_rates, get_active_fuel_file
from apps.imports.services.ratecard_operational import get_operational_pair, get_shared_ftp_operational_pair
from apps.imports.services.ratecard_walk import (
    ROOTS, Case, COMPLETE, PARTIAL, Sources, _cards, _zones, walk_case,
)


class ActiveFuelFileMissing(FileNotFoundError):
    """The active fuel record points to a missing upload."""

    def __init__(self, fuel_source):
        super().__init__(
            f"Cannot calculate fuel surcharges for {fuel_source.client.code}. "
            f"Active fuel upload #{fuel_source.pk} points to "
            f"'{fuel_source.uploaded_file.name}', which is missing from uploaded storage."
        )


@lru_cache(maxsize=8)
def _sources(rates_id, zones_id, fuel_id, rates_hash, zones_hash, fuel_hash, shared_fuel):
    rates_source = ExternalDataFile.objects.get(pk=rates_id, sha256=rates_hash)
    zones_source = ExternalDataFile.objects.get(pk=zones_id, sha256=zones_hash)
    try:
        fuel_rates = active_fuel_rates(fuel_id, fuel_hash, shared_fuel)
    except FileNotFoundError as exc:
        raise ActiveFuelFileMissing(ExternalDataFile.objects.get(pk=fuel_id)) from exc
    return Sources(
        rates_sha256=rates_source.sha256,
        zones_sha256=zones_source.sha256,
        fuel_sha256=fuel_hash,
        cards=_cards(RateCardLine.objects.filter(
            external_file=rates_source,
        ).order_by('source_row').values()),
        zones=_zones(ZoneSourceRow.objects.filter(
            external_file=zones_source,
        ).order_by('source_row').values()),
        fuel=fuel_rates,
    )


class OperationalRateEngine:
    def __init__(self, client):
        own_pair = get_operational_pair(client)
        self.pair = own_pair or get_shared_ftp_operational_pair()
        self.uses_shared_pair = own_pair is None and self.pair is not None
        self.fuel_source = None
        self.sources = None
        if not self.pair:
            return
        self.fuel_source = get_active_fuel_file(client)
        if self.fuel_source:
            rates_source, zones_source = self.pair
            self.sources = _sources(
                rates_source.pk, zones_source.pk, self.fuel_source.pk,
                rates_source.sha256, zones_source.sha256, self.fuel_source.sha256,
                bool((self.fuel_source.import_summary or {}).get('shared_ftp')),
            )

    @property
    def active(self):
        return self.pair is not None

    @staticmethod
    def supports(cfg):
        """Return whether the validated operational walker covers this service."""
        carrier = (cfg.carrier_service.carrier.code or '').strip().upper()
        service = (cfg.carrier_service.service_code or '').strip().upper()
        return (carrier, service) in ROOTS

    def quote(self, cfg, request, consolidated, *, customer_code='STH', audit=None):
        carrier = (cfg.carrier_service.carrier.code or '').strip().upper()
        service = (cfg.carrier_service.service_code or '').strip().upper()
        if self.sources is None:
            if audit is not None:
                audit['outcome'] = 'Source unavailable'
            return None, {
                'carrier': carrier, 'service': service, 'status': 'SOURCE_UNAVAILABLE',
                'message': 'The active fuel source is unavailable; no operational quote was produced.',
            }
        case = Case(
            carrier=carrier,
            service=service,
            customer=customer_code,
            suburb=request.suburb,
            state=request.state,
            postcode=str(request.postcode or ''),
            weight=consolidated.weight_total_kg,
            cubic=consolidated.cubic_total_m3,
            pallets=int(consolidated.pallet_count),
            cartons=int(consolidated.carton_count),
            tailgate=consolidated.tailgate,
            hand_unload=bool(cfg.hand_unload_enabled),
        )
        if audit is None:
            result = walk_case(self.sources, case)
        else:
            result = walk_case(self.sources, case, audit=audit['rows'])
            audit.update(
                zone=result['zone'], subzone=result['subzone'], path=result['path'],
                actual_weight=case.weight, cubic=case.cubic, raw_total=result['known_subtotal'],
                reasons=result['reasons'], warnings=result['warnings'],
            )
        if result['status'] == COMPLETE and result.get('total') is not None:
            return result, None
        public_status = {
            'COMPLETO': 'COMPLETE',
            'PARCIAL': 'PARTIAL',
            'SIN_COTIZACION': 'NO_QUOTE',
            'DESCONOCIDO': 'UNKNOWN',
            'FUERA_DE_ALCANCE': 'OUT_OF_SCOPE',
        }.get(result['status'], result['status'])
        if audit is not None:
            audit['outcome'] = public_status.replace('_', ' ').capitalize()
        pending = result.get('pending') or []
        reason_values = list(result.get('reasons') or [])
        reason_values.extend(item.get('reason') for item in pending if item.get('reason'))
        reason_values = list(dict.fromkeys(reason_values))
        reasons = ', '.join(reason_values) or public_status
        if result['status'] == PARTIAL and result.get('known_subtotal') is not None:
            unresolved = []
            for item in pending:
                name = (item.get('name') or '').strip()
                reason = (item.get('reason') or '').strip()
                label = f'{name} ({reason})' if name and reason else name or reason
                if label and label not in unresolved:
                    unresolved.append(label)
            unresolved_text = ', '.join(unresolved) or reasons
            message = (
                'A provisional operational estimate was produced from confirmed charges only. '
                f'These unresolved source charges are not included: {unresolved_text}. '
                'Please contact Steadfast Customer Service if required.'
            )
            return result, {
                'carrier': carrier,
                'service': service,
                'status': public_status,
                'message': message,
            }
        if 'ZONE_AMBIGUOUS' in reasons:
            message = (
                'The destination matches more than one zone. No automatic quote was produced. '
                'Please contact Steadfast Customer Service by phone to confirm the correct zone.'
            )
        else:
            message = (
                f'The operational rate procedure is incomplete ({reasons}). '
                'No automatic quote was produced; please contact Steadfast Customer Service if required.'
            )
        return None, {'carrier': carrier, 'service': service,
                      'status': public_status, 'message': message}
