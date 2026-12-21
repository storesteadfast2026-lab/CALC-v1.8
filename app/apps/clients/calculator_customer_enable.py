"""Manage a Translogic Customer's Freight Account status."""

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from .models import Client, Customer


class CalculatorCustomerConflict(ValidationError):
    """A Customer cannot be enabled without changing an existing relationship."""


def enable_calculator_customer(customer_id: int, *, active: bool | None = True) -> tuple[Client, bool]:
    """Return (Client, created). All callers use the same atomic operation."""
    try:
        return _enable_calculator_customer(customer_id, active=active)
    except IntegrityError as exc:
        raise CalculatorCustomerConflict(
            'Calculator Customer creation conflicted with another request. Reload and try again.'
        ) from exc


@transaction.atomic
def _enable_calculator_customer(customer_id: int, *, active: bool | None) -> tuple[Client, bool]:
    customer = Customer.objects.select_for_update().get(pk=customer_id)
    if customer.is_special or customer.code == '*':
        raise CalculatorCustomerConflict('The special Customer cannot become a Calculator Customer.')

    if customer.linked_client_id:
        client = Client.objects.select_for_update().get(pk=customer.linked_client_id)
        _set_account_active(client, active)
        return client, False

    existing = Client.objects.select_for_update().filter(code=customer.code).first()
    if existing is not None:
        owner = Customer.objects.filter(linked_client=existing).exclude(pk=customer.pk).first()
        if owner is not None:
            raise CalculatorCustomerConflict(
                f'Calculator Customer {existing.code} is already linked to Customer {owner.code}.'
            )
        # An existing Client keeps its Name. Active follows the explicit choice.
        _set_account_active(existing, active)
        client, created = existing, False
    else:
        client = Client(
            code=customer.code,
            name=customer.name,
            residential_fee_by_default=customer.code.casefold() == 'bab',
            active=active if active is not None else False,
            dimension_fallback_source=(
                'OUTER' if customer.code.casefold() == 'sth' else 'DEFAULT'
            ),
        )
        client.full_clean()
        client.save()
        created = True

    customer.linked_client = client
    # Historical imported rows may contain an empty raw_data payload. Validate
    # the relationship without revalidating unrelated import provenance.
    customer.full_clean(exclude=['raw_data'])
    customer.save(update_fields=['linked_client', 'updated_at'])
    return client, created


@transaction.atomic
def deactivate_calculator_customer(customer_id: int) -> Client:
    customer = Customer.objects.select_for_update().get(pk=customer_id)
    if not customer.linked_client_id:
        raise CalculatorCustomerConflict('This Customer does not have a Freight Account.')
    client = Client.objects.select_for_update().get(pk=customer.linked_client_id)
    _set_account_active(client, False)
    return client


def _set_account_active(client: Client, active: bool | None) -> None:
    if active is not None and client.active != active:
        client.active = active
        client.save(update_fields=['active', 'updated_at'])


@transaction.atomic
def set_calculator_quoting(customer_id: int, enabled: bool, *, linked_only: bool = False) -> bool:
    """Apply quoting permission and return whether the customer was eligible for the update."""
    if enabled and not linked_only:
        client, _ = enable_calculator_customer(customer_id, active=None)
    else:
        customer = Customer.objects.select_for_update().get(pk=customer_id)
        if not customer.linked_client_id or (linked_only and (customer.is_special or customer.code == '*')):
            return False
        client = Client.objects.select_for_update().get(pk=customer.linked_client_id)
    if client.quoting_enabled != enabled:
        client.quoting_enabled = enabled
        client.save(update_fields=['quoting_enabled', 'updated_at'])
    return True
