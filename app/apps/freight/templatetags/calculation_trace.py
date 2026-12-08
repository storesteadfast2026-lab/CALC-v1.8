from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django import template


register = template.Library()
CENT = Decimal('0.01')


def _decimal(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _round_money(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@register.filter
def trace_money(value):
    number = _decimal(value)
    if number is None:
        return '—'
    sign = '−' if number < 0 else ''
    return f'{sign}${_round_money(number.copy_abs()):,.2f}'


@register.filter
def trace_number(value):
    number = _decimal(value)
    return f'{number.normalize():f}' if number is not None else ''


@register.filter
def trace_percent(value):
    number = _decimal(value)
    return f'{trace_number(number * 100)}%' if number is not None else ''


@register.simple_tag
def trace_charges(option):
    charges = []
    raw_sum = Decimal('0')
    displayed_sum = Decimal('0')
    for rule in option.get('rows') or ():
        amount = _decimal(rule.get('amount'))
        if not amount:
            continue
        raw_sum += amount
        displayed_sum += _round_money(amount)
        charges.append({
            'rule': rule,
            'minimum_met': amount == _decimal(rule.get('minimum')),
        })

    # Only attribute the difference to rounding if the recorded charges reconcile.
    total = _decimal(option.get('total'))
    unrounded = _decimal(option.get('unrounded_total'))
    adjustment = None
    if total is not None and unrounded == raw_sum and abs(total - raw_sum) <= CENT:
        adjustment = total - displayed_sum
    return {'rows': charges, 'rounding': adjustment}
