"""Plain-language notes for the temporary calculator testing panel."""

REASONS = {
    'NO_ZONE': 'The destination has no matching carrier zone.',
    'ZONE_AMBIGUOUS': 'The destination matches more than one carrier zone.',
    'NO_RATE': 'No base freight rate matched this shipment.',
    'ZERO_PRICE': 'No positive base freight rate was available.',
    'CHAIN_STOPPED_BEFORE_FREIGHT': 'The base freight rate could not be calculated.',
    'ZONE_TYPE_NOT_IN_ZONES_CSV': 'The tariff data does not identify the destination zone type needed to check this charge.',
    'COLLECTION_ZONE_UNAVAILABLE': 'The pickup zone needed for this rate was unavailable.',
    'WORK_CODE_UNAVAILABLE': 'The tariff needs a shipment classification that the calculator does not have.',
    'MISSING_CARD': 'A rate table needed for this step was unavailable.',
    'CIRCULAR_REFERENCE': 'The linked rate tables did not lead to a usable rate.',
    'PRICE_RULE_UNCONFIRMED': 'The calculator could not confirm which amount to use for this charge.',
    'PRICE_LIMIT_UNCONFIRMED': 'The calculator could not confirm whether the shipment met the price limit for this charge.',
    'FUEL_NOT_IN_FILE': 'The current fuel data has no matching rate for this service.',
    'NO_CUBIC_FACTOR': 'The tariff is missing the factor needed to calculate chargeable weight.',
    'ZERO_PRICE_LINE': 'The rate data does not confirm whether this charge should be zero.',
}

SERVICE_OUTCOMES = {
    'No matching zone': REASONS['NO_ZONE'],
    'No matching rate': REASONS['NO_RATE'],
    'Ineligible for this shipment': 'This service is not available for the shipment details entered.',
    'Outside operational rate-card scope': 'Automatic rates are not available for this service.',
    'Source unavailable': 'Current fuel data was unavailable.',
    'Fuel rate unavailable': REASONS['FUEL_NOT_IN_FILE'],
    'Overlength rate unavailable': 'The shipment needs an overlength charge, but no rate was available.',
}


def quote_diagnostics(trace, results):
    result_status = {
        (result.carrier.upper(), result.service.upper()):
        (result.details or {}).get('operational_status', 'COMPLETE')
        for result in results
    }
    notices = {}
    for entry in trace:
        key = (entry['carrier'].upper(), entry['service'].upper())
        status = result_status.get(key, 'NO_QUOTE')
        outcome = entry['outcome']
        if status == 'COMPLETE' or (status == 'PROVISIONAL' and outcome != 'Provisional'):
            continue
        if results and outcome in {'Outside operational rate-card scope', 'Ineligible for this shipment'}:
            continue

        if outcome in SERVICE_OUTCOMES:
            lines = [SERVICE_OUTCOMES[outcome]]
        else:
            lines = [REASONS[code] for code in entry.get('reasons', []) if code in REASONS]
            for row in entry.get('rows', []):
                if row.get('outcome') != 'Unresolved':
                    continue
                reason = REASONS.get(row.get('reason'), 'The calculator could not evaluate this rate rule.')
                name = (row.get('name') or '').strip()
                lines.append(f'{name} — {reason}' if name else reason)
            if not lines:
                lines = ['The calculator could not confirm the remaining charges.' if status == 'PROVISIONAL'
                         else 'The calculator could not confirm a freight rate for this service.']
        notice = notices.setdefault(key, {
            'service': ' '.join(key), 'status': status, 'reasons': [],
        })
        notice['reasons'] = list(dict.fromkeys([*notice['reasons'], *lines]))

    for key, status in result_status.items():
        if status == 'PROVISIONAL' and key not in notices:
            notices[key] = {
                'service': ' '.join(key), 'status': status,
                'reasons': ['The calculator could not confirm the remaining charges.'],
            }
    if not results and not notices:
        return [{
            'service': '', 'status': 'NO_QUOTE',
            'reasons': ['No active carrier service was available for this customer and shipment.'],
        }]
    return list(notices.values())
