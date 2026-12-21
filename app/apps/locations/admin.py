from django import forms
from django.contrib import admin
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.urls import path
from django.utils.translation import ngettext

from apps.clients.models import Client, Customer

from .bulk_assignments import bulk_address_assignments
from .models import FromAddress, FromAddressCustomer, Suburb


class FromAddressForm(forms.ModelForm):
    available_to_all = forms.BooleanField(
        required=False,
        label='All Calculator Customers',
        help_text='Give access to this address to current and future Calculator Customers.',
    )
    customers = forms.ModelMultipleChoiceField(
        Client.objects.filter(Client.CAN_QUOTE),
        required=False,
        label='Assigned Customers',
        widget=FilteredSelectMultiple('Calculator Customers', is_stacked=False),
        help_text='Choose which Customers can use this address when All Calculator Customers is off.',
    )
    default_customers = forms.ModelMultipleChoiceField(
        Client.objects.filter(Client.CAN_QUOTE),
        required=False,
        label='Default From address for',
        widget=FilteredSelectMultiple('Default address customers', is_stacked=False),
        help_text='The calculator preselects this address for these customers. Each customer has one default.',
    )

    class Meta:
        model = FromAddress
        fields = (
            'name', 'address_line_1', 'address_line_2', 'suburb', 'state', 'postcode', 'country', 'active',
            'available_to_all', 'customers', 'default_customers',
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            for field in ('suburb', 'state', 'postcode'):
                if not getattr(self.instance, field):
                    self.fields[field].required = False
            assignments = self.instance.assignments.filter(customer__in=self.fields['customers'].queryset)
            self.initial['customers'] = list(assignments.values_list('customer_id', flat=True))
            self.initial['default_customers'] = list(
                assignments.filter(is_default=True).values_list('customer_id', flat=True)
            )

    def clean(self):
        cleaned = super().clean()
        customers = cleaned.get('customers')
        defaults = cleaned.get('default_customers')
        if cleaned.get('available_to_all') or customers is None:
            return cleaned
        has_inactive_assignments = self.instance.pk and self.instance.assignments.exclude(
            customer__in=self.fields['customers'].queryset,
        ).exists()
        if not customers and not has_inactive_assignments:
            self.add_error('customers', 'Choose at least one Customer or select All Calculator Customers.')
        if defaults is not None and set(defaults) - set(customers):
            self.add_error('default_customers', 'Add each default customer to Assigned Customers first.')
        return cleaned

    @transaction.atomic
    def save_assignments(self):
        assigned = {customer.pk for customer in self.cleaned_data['customers']}
        defaults = {customer.pk for customer in self.cleaned_data['default_customers']}
        assignments = self.instance.assignments
        existing = set(assignments.values_list('customer_id', flat=True))
        eligible = set(
            Client.objects.select_for_update()
            .filter(Client.CAN_QUOTE, pk__in=assigned | defaults | existing)
            .order_by('pk')
            .values_list('pk', flat=True)
        )
        defaults &= eligible
        assigned = (assigned & eligible) | defaults
        removed = (existing & eligible) - assigned
        if removed:
            assignments.filter(customer_id__in=removed).delete()
        FromAddressCustomer.objects.bulk_create([
            FromAddressCustomer(address=self.instance, customer_id=customer_id)
            for customer_id in sorted(assigned - existing)
        ])
        assignments.filter(is_default=True, customer_id__in=eligible - defaults).update(is_default=False)
        FromAddressCustomer.objects.filter(is_default=True, customer_id__in=defaults).exclude(
            address=self.instance,
        ).update(is_default=False)
        assignments.filter(customer_id__in=defaults, is_default=False).update(is_default=True)


class FromAddressCustomerFilter(admin.SimpleListFilter):
    title = 'Customer'
    parameter_name = 'customer'

    def lookups(self, request, model_admin):
        self.customer = None
        value = self.value()
        if value is None:
            return ()
        customer_admin = model_admin.admin_site.get_model_admin(Customer)
        if customer_admin.has_view_permission(request):
            try:
                pk = forms.IntegerField(min_value=1, max_value=2**63 - 1).clean(value)
            except ValidationError:
                pass
            else:
                self.customer = Customer.objects.filter(
                    pk=pk, linked_client__in=Client.objects.filter(Client.CAN_QUOTE),
                ).first()
        return ((value, str(self.customer) if self.customer else 'Customer unavailable'),)

    def queryset(self, request, queryset):
        if self.customer is None:
            return queryset.none()
        return queryset.for_customer(self.customer.linked_client_id)


@admin.register(FromAddress)
class FromAddressAdmin(admin.ModelAdmin):
    form = FromAddressForm
    list_display = ('name', 'suburb', 'state', 'postcode', 'assigned_to', 'active')
    list_filter = (FromAddressCustomerFilter, 'available_to_all', 'state', 'active')
    search_fields = ('name', 'suburb', 'postcode')
    fieldsets = (
        (None, {'fields': ('name', 'address_line_1', 'address_line_2', 'suburb', 'state', 'postcode', 'country', 'active')}),
        ('Customer assignment', {'fields': ('available_to_all', 'customers', 'default_customers')}),
    )

    def get_urls(self):
        return [
            path(
                'bulk-assignments/', self.admin_site.admin_view(self.bulk_assignments_view),
                name='locations_fromaddress_bulk_assignments',
            ),
        ] + super().get_urls()

    def bulk_assignments_view(self, request):
        return bulk_address_assignments(request, self)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(customer_count=Count(
            'assignments', filter=Q(assignments__customer__in=Client.objects.filter(Client.CAN_QUOTE)),
        ))

    @admin.display(description='Assigned to')
    def assigned_to(self, obj):
        if obj.available_to_all:
            return 'All Calculator Customers'
        return ngettext('%d Customer', '%d Customers', obj.customer_count) % obj.customer_count

    def save_model(self, request, obj, form, change):
        if not obj.available_to_all:
            obj.default_for_all = False
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        form.save_assignments()

@admin.register(Suburb)
class SuburbAdmin(admin.ModelAdmin):
    list_display = ('suburb_name', 'state', 'postcode')
    list_display_links = None
    search_fields = ('suburb_name', 'state', 'postcode')
    readonly_fields = ('suburb_name', 'state', 'postcode', 'normalized_key')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
