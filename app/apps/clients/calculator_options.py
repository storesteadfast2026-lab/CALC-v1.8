from django.db.models import F

from .models import CustomerCalculatorOptions, FreightCalculator


def general_calculator_options():
    return CustomerCalculatorOptions(cubic_margin_options=[0])


def current_freight_calculators():
    return FreightCalculator.objects.filter(active=True, archived_at__isnull=True)


def effective_calculator_options(client_ids):
    """Resolve saved Customer preferences, active legacy settings, then defaults."""
    general = general_calculator_options()
    customer_options = CustomerCalculatorOptions.objects.filter(
        customer__linked_client_id__in=client_ids,
    ).annotate(linked_client_id=F('customer__linked_client_id'))
    effective = {
        options.linked_client_id: general if options.use_general_defaults else options
        for options in customer_options
    }
    for calculator in current_freight_calculators().filter(client_id__in=set(client_ids) - effective.keys()):
        effective[calculator.client_id] = calculator
    return {client_id: effective.get(client_id, general) for client_id in client_ids}
