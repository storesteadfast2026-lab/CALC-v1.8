from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.clients.models import Client

from .models import FromAddress, FromAddressCustomer


class BulkAddressAssignmentForm(forms.Form):
    addresses = FromAddress.objects.filter(active=True)
    customers = Client.objects.filter(Client.CAN_QUOTE)
    changes = forms.JSONField()

    def clean_changes(self):
        changes = self.cleaned_data['changes']
        if not isinstance(changes, list) or not changes:
            raise forms.ValidationError('Select customers and change an address assignment.')

        entries = {}
        defaults = set()
        for change in changes:
            if (
                not isinstance(change, list) or len(change) != 3
                or type(change[0]) is not int or type(change[1]) is not int
                or change[2] not in ('add', 'default', 'remove')
            ):
                raise forms.ValidationError('Invalid address assignment. Refresh and try again.')
            customer_id, address_id, action = change
            pair = (customer_id, address_id)
            if pair in entries or (action == 'default' and customer_id in defaults):
                raise forms.ValidationError('Choose one default address per customer.')
            entries[pair] = action
            if action == 'default':
                defaults.add(customer_id)
        return entries


@transaction.atomic
def apply_assignments(changes, model_admin, request):
    address_ids = {address_id for _, address_id in changes}
    customer_ids = {customer_id for customer_id, _ in changes}
    addresses = {
        address.pk: address for address in BulkAddressAssignmentForm.addresses.select_for_update().filter(
            pk__in=address_ids,
        ).order_by('pk')
    }
    if addresses.keys() != address_ids:
        raise forms.ValidationError('A selected address is no longer active.')
    if any(not model_admin.has_change_permission(request, address) for address in addresses.values()):
        raise PermissionDenied
    customers = {
        customer.pk: customer for customer in BulkAddressAssignmentForm.customers.select_for_update().filter(
            pk__in=customer_ids,
        ).order_by('pk')
    }
    if customers.keys() != customer_ids:
        raise forms.ValidationError('Some selected customers are no longer available for quoting. Refresh and try again.')

    batches = {}
    for (customer_id, address_id), action in changes.items():
        if action == 'remove' and addresses[address_id].available_to_all:
            raise forms.ValidationError('Shared addresses are available to all customers.')
        batches.setdefault((action, address_id), set()).add(customer_id)

    changed = 0
    blocked = set()
    for (action, address_id), ids in sorted(batches.items()):
        count, skipped = apply_address(addresses[address_id], ids, customers, action)
        changed += count
        blocked.update(skipped)
    return changed, sorted(blocked)


def apply_address(address, customer_ids, customers, action):
    assignments = FromAddressCustomer.objects.filter(address=address, customer_id__in=customer_ids)
    existing = dict(assignments.values_list('customer_id', 'is_default'))
    if action == 'remove':
        blocked = [customers[customer_id].code for customer_id in customer_ids if existing.get(customer_id)]
        removed, _ = assignments.filter(is_default=False).delete()
        return removed, blocked

    if action == 'add' and address.available_to_all:
        return 0, []

    missing = customer_ids - existing.keys()
    FromAddressCustomer.objects.bulk_create([
        FromAddressCustomer(address=address, customer_id=customer_id)
        for customer_id in sorted(missing)
    ])
    if action == 'default':
        FromAddressCustomer.objects.filter(customer_id__in=customer_ids, is_default=True).exclude(
            address=address,
        ).update(is_default=False)
        changed = assignments.filter(is_default=False).update(is_default=True)
    else:
        changed = len(missing)
    return changed, []


@require_http_methods(['GET', 'POST'])
def bulk_address_assignments(request, model_admin):
    if not model_admin.has_change_permission(request):
        raise PermissionDenied

    admin_site = model_admin.admin_site
    url = reverse('admin:locations_fromaddress_bulk_assignments', current_app=admin_site.name)
    form = BulkAddressAssignmentForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        changes = form.cleaned_data['changes']
        try:
            changed, blocked = apply_assignments(changes, model_admin, request)
        except forms.ValidationError as error:
            form.add_error(None, error)
        else:
            if changed:
                model_admin.message_user(request, 'Address assignments saved.')
            if blocked:
                model_admin.message_user(
                    request, f'Choose another default address before removing this one for {", ".join(blocked)}.',
                    level=messages.WARNING,
                )
            if not changed and not blocked:
                model_admin.message_user(request, 'No assignments needed updating.')
            return HttpResponseRedirect(url)

    addresses = list(form.addresses.all())
    customers = list(form.customers.all())
    customer_addresses = {customer.pk: {} for customer in customers}
    for customer_id, address_id, is_default in FromAddressCustomer.objects.filter(
        customer_id__in=customer_addresses, address__active=True,
    ).values_list('customer_id', 'address_id', 'is_default'):
        customer_addresses[customer_id][address_id] = is_default

    rows = []
    assignment_state = {}
    for customer in customers:
        assignments = customer_addresses[customer.pk]
        default = next((item for item in addresses if assignments.get(item.pk)), None)
        available = [item for item in addresses if item.available_to_all or item.pk in assignments]
        rows.append({'customer': customer, 'address_names': [item.name for item in available], 'default': default})
        assignment_state[customer.pk] = {
            'default': default.pk if default else None,
            'address_ids': [item.pk for item in available],
        }

    request.current_app = admin_site.name
    return TemplateResponse(request, 'admin/locations/fromaddress/bulk_assignments.html', {
        **admin_site.each_context(request),
        'title': 'From Addresses',
        'opts': model_admin.opts,
        'form': form,
        'addresses': addresses,
        'rows': rows,
        'assignment_state': assignment_state,
        'workspace_url': url,
    })
