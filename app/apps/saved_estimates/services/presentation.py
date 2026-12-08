from apps.carriers.labels import carrier_names


def named_results(snapshot):
    results = snapshot or []
    names = carrier_names(result.get('carrier') for result in results)
    return [
        {**result, 'carrier_name': names.get(result.get('carrier')) or result.get('carrier')}
        for result in results
    ]
