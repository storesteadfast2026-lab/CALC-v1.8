from collections import defaultdict
from dataclasses import dataclass
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.http import HttpResponseNotAllowed, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse

from apps.carriers.models import Carrier, ClientCarrierConfig

from .models import Customer, CustomerCarrierProfileAssignment


@dataclass(frozen=True)
class AssignmentPage:
    slug: str
    object_name: str
    title: str
    by_customer: bool

    @property
    def url_name(self):
        return f'clients_customer_{self.slug.replace("-", "_")}'


ASSIGNMENT_PAGES = (
    AssignmentPage('profiles-by-customer', 'ProfilesByCustomer', 'Carrier Profiles by Customer', True),
    AssignmentPage('customers-by-profile', 'CustomersByProfile', 'Customers by Carrier Profile', False),
)


class ProfileSelect(forms.Select):
    unavailable_carriers = ()

    def optgroups(self, name, value, attrs=None):
        groups = super().optgroups(name, value, attrs)
        if self.unavailable_carriers:
            group_index = len(groups)
            options = [
                self.create_option(name, '', f'{carrier.code} · {status}', False, group_index,
                                   subindex=index)
                for index, (carrier, status) in enumerate(self.unavailable_carriers)
            ]
            for option in options:
                option['attrs']['disabled'] = True
            groups.append(('Carriers without an assignable profile', options, group_index))
        return groups


class ProfileChoiceField(forms.ModelChoiceField):
    widget = ProfileSelect

    def label_from_instance(self, profile):
        ratecard = f' · Ratecard {profile.ratecard}' if profile.ratecard else ''
        return f'{profile.carrier_service} · {profile.client.code}{ratecard}'


class AssignProfilesForm(forms.Form):
    operation = forms.ChoiceField(choices=(('assign', 'Assign'), ('unassign', 'Unassign')), required=False)

    def __init__(self, page, customers, profiles, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if page.by_customer:
            self.fields['customers'] = forms.ModelMultipleChoiceField(customers, label='Customers')
            self.fields['profiles'] = ProfileChoiceField(profiles, label='Carrier profile')
        else:
            self.fields['customers'] = forms.ModelChoiceField(customers, label='Customer')
            self.fields['profiles'] = forms.ModelMultipleChoiceField(profiles, label='Carrier profiles')


class CustomerProfileChangesForm(forms.Form):
    changes = forms.JSONField()

    def __init__(self, customers, profiles, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['customers'] = forms.ModelMultipleChoiceField(customers)
        self.profiles = {profile.pk: profile for profile in profiles}

    def clean(self):
        data = super().clean()
        if 'changes' not in data or 'customers' not in data:
            return data
        changes = data['changes']
        customer_ids = {customer.pk for customer in data['customers']}
        updates = defaultdict(list)
        seen = set()
        if not isinstance(changes, list) or not changes:
            raise forms.ValidationError('Select at least one carrier profile change.')
        for change in changes:
            if not isinstance(change, list) or len(change) != 3:
                raise forms.ValidationError('Invalid carrier profile change.')
            customer_id, profile_id, assigned = change
            if (
                type(customer_id) is not int or customer_id not in customer_ids
                or type(profile_id) is not int or profile_id not in self.profiles
                or type(assigned) is not bool or (customer_id, profile_id) in seen
            ):
                raise forms.ValidationError('Invalid carrier profile change.')
            seen.add((customer_id, profile_id))
            updates[customer_id].append((self.profiles[profile_id], assigned))
        data['updates'] = updates
        return data


def profile_key(profile):
    return profile.client_id, profile.carrier_service_id


def unavailable_carriers(profiles):
    available_ids = {profile.carrier_service.carrier_id for profile in profiles}
    configs = ClientCarrierConfig.objects.filter(carrier_service__carrier_id=OuterRef('pk'))
    carriers = Carrier.objects.exclude(pk__in=available_ids).annotate(has_profile=Exists(configs))
    return [
        (carrier, 'Carrier inactive' if not carrier.active else
         'No active service' if carrier.has_profile else 'No profile configured')
        for carrier in carriers
    ]


def assignable_customers(customers):
    return customers.filter(is_special=False).exclude(code='*')


def assignable_profiles():
    return ClientCarrierConfig.objects.filter(
        carrier_service__active=True, carrier_service__carrier__active=True,
    ).select_related('client', 'carrier_service__carrier').order_by(
        'carrier_service__carrier__code', 'carrier_service__service_code', 'client__code',
    )


def notify_assignment_result(customer_admin, request, form, page):
    changed, skipped = save_assignments(form, page, customer_admin, request)
    unassign = form.cleaned_data['operation'] == 'unassign'
    if changed:
        action = 'removed' if unassign else 'added'
        customer_admin.message_user(request, f'Assignments {action}: {changed}.', messages.SUCCESS)
    if skipped:
        reason = 'No assignment saved in Customers' if unassign else 'Already assigned'
        customer_admin.message_user(request, f'{reason}: {skipped}.', messages.INFO)


def save_assignments(form, page, customer_admin, request):
    customers = form.cleaned_data['customers']
    profiles = form.cleaned_data['profiles']
    unassign = form.cleaned_data['operation'] == 'unassign'
    if page.by_customer:
        profiles = [profiles]
    else:
        customers = [customers]

    results = apply_profile_changes(
        {customer.pk: [(profile, not unassign) for profile in profiles] for customer in customers},
        customer_admin, request,
    )
    changed = results[not unassign]
    return changed, len(customers) * len(profiles) - changed


@transaction.atomic
def apply_profile_changes(updates, customer_admin, request):
    customers = Customer.objects.select_for_update().filter(pk__in=updates).order_by('pk')
    changed = {True: 0, False: 0}
    for customer in customers:
        updated_profiles = {True: [], False: []}
        for profile, assigned in updates[customer.pk]:
            key = {
                'customer': customer,
                'profile_account_id': profile.client_id,
                'carrier_service_id': profile.carrier_service_id,
            }
            if assigned:
                _, was_updated = CustomerCarrierProfileAssignment.objects.get_or_create(**key)
            else:
                was_updated = CustomerCarrierProfileAssignment.objects.filter(**key).delete()[0] > 0
            if was_updated:
                updated_profiles[assigned].append(f'{profile.carrier_service} ({profile.client.code})')
                changed[assigned] += 1
        for assigned, action in ((True, 'Assigned'), (False, 'Unassigned')):
            if updated_profiles[assigned]:
                customer_admin.log_change(
                    request, customer, f'{action} carrier profiles: {", ".join(updated_profiles[assigned])}.',
                )
    return changed


def customer_profile_membership(profiles):
    profile_ids = {profile_key(profile): profile.pk for profile in profiles}
    membership = defaultdict(list)
    assignments = CustomerCarrierProfileAssignment.objects.values_list(
        'profile_account_id', 'carrier_service_id', 'customer_id',
    )
    for account_id, service_id, customer_id in assignments:
        profile_id = profile_ids.get((account_id, service_id))
        if profile_id is not None:
            membership[profile_id].append(customer_id)
    return dict(membership)


def assignment_rows(page, customers, profiles, carriers_without_profiles):
    profile_customers = defaultdict(set)
    customer_profiles = defaultdict(set)
    assignments = CustomerCarrierProfileAssignment.objects.filter(customer__in=customers).select_related(
        'customer', 'carrier_service__carrier', 'profile_account',
    )
    available_keys = {profile_key(profile) for profile in profiles}
    unavailable = {}
    for assignment in assignments:
        service = assignment.carrier_service
        key = assignment.profile_account_id, assignment.carrier_service_id
        profile_customers[key].add(assignment.customer.code)
        customer_profiles[assignment.customer_id].add(str(service))
        if key not in available_keys:
            unavailable[key] = (service, assignment.profile_account.code)

    if page.by_customer:
        return [
            {'pk': customer.pk, 'code': customer.code, 'detail': customer.name,
             'related_codes': sorted(customer_profiles[customer.pk]), 'selectable': True}
            for customer in customers
        ]

    rows = [
        {'pk': profile.pk, 'code': str(profile.carrier_service),
         'detail': ' · '.join(filter(None, (profile.client.code, profile.ratecard))),
         'related_codes': sorted(profile_customers[profile_key(profile)]), 'selectable': True}
        for profile in profiles
    ]
    rows.extend(
        {'code': str(service), 'detail': f'{account} · Profile unavailable',
         'related_codes': sorted(profile_customers[key]), 'selectable': False}
        for key, (service, account) in unavailable.items()
    )
    carriers_with_saved_links = {service.carrier_id for service, _ in unavailable.values()}
    rows.extend(
        {'code': carrier.code, 'detail': ' · '.join(filter(None, (carrier.name, status))),
         'related_codes': [], 'selectable': False}
        for carrier, status in carriers_without_profiles if carrier.pk not in carriers_with_saved_links
    )
    return sorted(rows, key=lambda row: (row['code'], row['detail']))


def carrier_profile_assignment_view(customer_admin, request, page):
    if not customer_admin.has_view_permission(request):
        raise PermissionDenied
    if request.method not in ('GET', 'HEAD', 'POST'):
        return HttpResponseNotAllowed(['GET', 'HEAD', 'POST'])

    customers = assignable_customers(Customer.objects.all())
    profiles = assignable_profiles()
    multiple_name, single_name = ('customers', 'profiles') if page.by_customer else ('profiles', 'customers')
    state = request.POST if request.method == 'POST' else request.GET
    search = state.get('search', '')[:200]
    carrier_filter = state.get('carrier_filter', '')[:80] if page.by_customer else ''
    form = AssignProfilesForm(
        page, customers, profiles, request.POST if request.method == 'POST' else None,
        initial={multiple_name: request.GET.get('selected', '').split(','), single_name: request.GET.get('target')},
    )
    if request.method == 'POST' and form.is_valid():
        notify_assignment_result(customer_admin, request, form, page)
        selection = urlencode({
            'selected': ','.join(str(record.pk) for record in form.cleaned_data[multiple_name]),
            'target': form.cleaned_data[single_name].pk,
            'search': search,
            'carrier_filter': carrier_filter,
        })
        url = reverse(f'admin:{page.url_name}', current_app=customer_admin.admin_site.name)
        return HttpResponseRedirect(f'{url}?{selection}')

    carriers_without_profiles = unavailable_carriers(profiles)
    if page.by_customer:
        form.fields['profiles'].widget.unavailable_carriers = carriers_without_profiles
    multiple_field = form[multiple_name]
    request.current_app = customer_admin.admin_site.name
    return TemplateResponse(request, 'admin/clients/customer/carrier_profile_assignments.html', {
        **customer_admin.admin_site.each_context(request),
        'title': page.title,
        'page': page,
        'multiple_field': multiple_field,
        'single_field': form[single_name],
        'operation_errors': form['operation'].errors,
        'search': search,
        'carrier_filter': carrier_filter,
        'selected_ids': multiple_field.value() or [],
        'rows': assignment_rows(page, customers, profiles, carriers_without_profiles),
    })
