"""Customer master and Calculator Customer administration."""

import hashlib
import logging
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlencode

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.views.autocomplete import AutocompleteJsonView
from django.contrib.admin.widgets import AutocompleteSelectMultiple
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Exists, OuterRef, Prefetch, Q, Subquery, prefetch_related_objects
from django.http import (
    Http404, HttpResponseBadRequest, HttpResponseNotAllowed, HttpResponseRedirect, JsonResponse, QueryDict,
)
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from apps.authentication_gateway.services import is_django_administrator
from apps.carriers.models import Carrier
from apps.imports.models import ProductMaster
from apps.locations.models import FromAddress
from config.admin_widgets import NumericUnitNumberInput, UnitTextarea

from .calculator_options import current_freight_calculators, general_calculator_options
from .customer_import import (
    MAX_UPLOAD_BYTES, CustomerImportError, import_customers,
    master_state_digest, preview_customers,
)
from .calculator_customer_enable import CalculatorCustomerConflict, set_calculator_quoting
from .carrier_profile_assignments import (
    ASSIGNMENT_PAGES, AssignProfilesForm, CustomerProfileChangesForm, apply_profile_changes,
    assignable_customers, assignable_profiles, carrier_profile_assignment_view, customer_profile_membership,
    notify_assignment_result, unavailable_carriers,
)
from .models import (
    Client, CommercialCustomer, Customer, CustomerCalculatorOptions, CustomerCarrierProfileAssignment, CustomerImport,
    CustomerSection, FreightCalculator,
)


logger = logging.getLogger(__name__)
COMMERCIAL_ASSOCIATION_SALT = 'clients.customer.commercial_association'


class CalculatorOptionsForm(forms.ModelForm):
    class Meta:
        model = FreightCalculator
        fields = (
            'custom_freight_enabled', 'cubic_margin_enabled',
            'cubic_margin_options', 'visible_history_days',
        )
        widgets = {
            'cubic_margin_options': UnitTextarea('%', attrs={'rows': 2}),
            'visible_history_days': NumericUnitNumberInput('days'),
        }
        help_texts = {
            'cubic_margin_options': (
                'Enter whole numbers from 0 to 20 in brackets, without % signs. '
                'Use [] for 0% only, or [0, 5, 10] to offer 0%, 5% and 10%.'
            ),
        }


class CustomerCalculatorOptionsForm(CalculatorOptionsForm):
    use_general_defaults = forms.TypedChoiceField(
        label='Settings',
        choices=(('True', 'Use general defaults'), ('False', 'Customize for this customer')),
        coerce=lambda value: str(value) == 'True',
    )
    residential_fee_by_default = Client._meta.get_field('residential_fee_by_default').formfield()

    class Meta(CalculatorOptionsForm.Meta):
        model = CustomerCalculatorOptions
        fields = ('use_general_defaults', *CalculatorOptionsForm.Meta.fields)

    def __init__(self, *args, account=None, **kwargs):
        super().__init__(*args, **kwargs)
        if account is None:
            self.fields.pop('residential_fee_by_default')
        else:
            self.initial['residential_fee_by_default'] = account.residential_fee_by_default
        for name, field in self.fields.items():
            field.widget.attrs['form'] = 'customer-calculator-options-form'
            if name == 'residential_fee_by_default':
                field.disabled = self.is_bound and name not in self.data
                continue
            if name != 'use_general_defaults' and self.is_bound and self.data.get('use_general_defaults') == 'True':
                field.disabled = True

    def clean_cubic_margin_options(self):
        options = self.cleaned_data['cubic_margin_options']
        if self.cleaned_data.get('use_general_defaults'):
            return options
        if options is None:
            return []
        if not isinstance(options, list) or any(type(value) is not int or not 0 <= value <= 20 for value in options):
            raise forms.ValidationError('Enter a list of whole numbers from 0 to 20.')
        return options


def customer_calculator_options(customer):
    options = getattr(customer, 'calculator_options', None)
    if options is not None:
        return options
    options = general_calculator_options()
    options.customer = customer
    if customer.linked_client_id:
        legacy = current_freight_calculators().filter(client_id=customer.linked_client_id).first()
        if legacy is not None:
            options.use_general_defaults = False
            for field in CalculatorOptionsForm.Meta.fields:
                setattr(options, field, getattr(legacy, field))
    return options


class CustomerUploadForm(forms.Form):
    file = forms.FileField(label='Customer workbook (.xls)')

    def clean_file(self):
        upload = self.cleaned_data['file']
        if Path(upload.name).suffix.lower() != '.xls' or upload.size > MAX_UPLOAD_BYTES:
            raise forms.ValidationError('Select a legacy .xls workbook of no more than 5 MB.')
        return upload


class CustomerDimensionFallbackForm(forms.Form):
    dimension_fallback_source = forms.ChoiceField(
        choices=Client.DIMENSION_FALLBACK_OVERRIDE_CHOICES,
        widget=forms.Select(attrs={'form': 'customer-dimension-fallback-form'}),
    )


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    exclude = ('cubic_dimension_confirmation_factor',)
    list_display = ('code', 'name', 'dimension_fallback_source', 'active',
                    'translogic_link', 'updated_at')
    list_filter = ('dimension_fallback_source', 'active')
    list_select_related = ('translogic_customer',)
    search_fields = ('code', 'name')
    readonly_fields = ('active', 'translogic_link')

    def get_model_perms(self, request):
        # Freight accounts are managed from Customers.
        return {}

    def has_add_permission(self, request):
        return False

    def save_model(self, request, obj, form, change):
        if form.changed_data:
            obj.save(update_fields=[*form.changed_data, 'updated_at'])

    @admin.display(description='Translogic Customer')
    def translogic_link(self, obj):
        customer = getattr(obj, 'translogic_customer', None)
        if customer:
            return format_html('<a href="{}">{}</a>',
                               reverse('admin:clients_customer_change', args=[customer.pk]), customer.code)
        return self.get_empty_value_display()


class AllowQuotesFilter(admin.SimpleListFilter):
    title = 'Calculator access'
    parameter_name = 'quoting'

    def lookups(self, request, model_admin):
        return (('yes', 'Active'), ('no', 'Inactive'))

    def queryset(self, request, queryset):
        if self.value() in ('yes', 'no'):
            accounts = Client.objects.filter(Client.CAN_QUOTE)
            if self.value() == 'yes':
                return queryset.filter(linked_client__in=accounts)
            return queryset.exclude(linked_client__in=accounts)
        return queryset


class CommercialCustomerFilter(admin.SimpleListFilter):
    title = 'Commercial group'
    parameter_name = 'commercial_customer'

    def lookups(self, request, model_admin):
        groups = CommercialCustomer.objects.order_by('code').values_list('pk', 'code')
        return [('none', 'Not linked'), *((str(pk), code) for pk, code in groups)]

    def queryset(self, request, queryset):
        if self.value() == 'none':
            return queryset.filter(commercial_section__isnull=True)
        if self.value() in dict(self.lookup_choices):
            return queryset.filter(commercial_section__commercial_customer_id=self.value())
        return queryset


def carrier_code_match(code):
    links = CustomerCarrierProfileAssignment.objects.filter(
        customer_id=OuterRef('pk'), carrier_service__carrier__code__iexact=code,
    )
    return Q(Exists(links))


class AssignedCarrierFilter(admin.SimpleListFilter):
    title = 'Carrier code'
    parameter_name = 'carrier_filter'

    def __init__(self, request, params, model, model_admin):
        params.pop('profile_review', None)
        super().__init__(request, params, model, model_admin)

    def lookups(self, request, model_admin):
        codes = Carrier.objects.order_by('code').values_list('code', flat=True)
        return [(code, code) for code in codes]

    def choices(self, changelist):
        yield {
            'selected': not self.value(),
            'query_string': changelist.get_query_string(remove=[self.parameter_name, 'profile_review']),
            'display': 'All',
        }
        selected_code = (self.value() or '').casefold()
        for code, label in self.lookup_choices:
            yield {
                'selected': code.casefold() == selected_code,
                'query_string': changelist.get_query_string({self.parameter_name: code}, remove=['profile_review']),
                'display': label,
            }

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        review_ids = [
            value for value in request.GET.get('profile_review', '').split(',')
            if value.isascii() and value.isdecimal() and len(value) <= 18
        ]
        return queryset.filter(carrier_code_match(self.value()[:80]) | Q(pk__in=review_ids))


class CommercialAssociationForm(forms.Form):
    commercial_customer = forms.ModelChoiceField(
        label='Commercial group', required=False,
        queryset=CommercialCustomer.objects.order_by('name', 'code'),
    )
    new_code = forms.CharField(label='Code', max_length=CommercialCustomer._meta.get_field('code').max_length,
                               required=False)
    new_name = forms.CharField(label='Name', max_length=CommercialCustomer._meta.get_field('name').max_length,
                               required=False)
    confirm_moves = forms.BooleanField(label='Confirm moving these customers', required=False)
    association_token = forms.CharField(widget=forms.HiddenInput)

    def clean(self):
        data = super().clean()
        existing, code, name = (data.get(key) for key in ('commercial_customer', 'new_code', 'new_name'))
        if not self.errors and (bool(existing) == bool(code and name) or (existing and (code or name))):
            raise forms.ValidationError('Select an existing group or enter both a code and a name for a new group.')
        return data


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    change_list_template = 'admin/clients/customer/change_list.html'
    change_form_template = 'admin/clients/customer/change_form.html'
    list_display = ('code', 'name', 'from_addresses', 'commercial_customer', 'freight_account', 'allow_quotes',
                    'carrier_profile_codes', 'group', 'group1', 'group2', 'wh_pick_code', 'source_date', 'is_special')
    search_fields = ('code', 'name', 'commercial_section__commercial_customer__name',
                     'commercial_section__commercial_customer__code', 'linked_client__code', 'group', 'group1', 'group2')
    list_filter = (AllowQuotesFilter, AssignedCarrierFilter, CommercialCustomerFilter,
                   'group', 'group1', 'group2', 'is_special')
    list_select_related = ('linked_client', 'commercial_section__commercial_customer')
    actions = ('associate_commercial_customer',)
    actions_on_top = False
    account_fields = ('freight_account_summary', 'dimension_fallback')
    source_fields = ('group', 'group1', 'group2', 'their_code',
                     'wh_pick_code', 'acn', 'abn', 'gst_code', 'sett_days',
                     'paydays_type', 'source_date', 'source_user', 'is_special',
                     'source_row_number', 'created_at', 'updated_at')
    readonly_fields = ('code', 'name', *account_fields, *source_fields)

    fieldsets = (
        (None, {'fields': ('code', 'name')}),
        ('Freight Account', {'fields': account_fields}),
        (None, {'fields': source_fields}),
    )

    def can_view_from_addresses(self, request):
        return self.admin_site.get_model_admin(FromAddress).has_view_permission(request)

    def get_queryset(self, request):
        latest_master = ProductMaster.objects.filter(status='VALIDATED').order_by('-uploaded_at', '-pk')
        return super().get_queryset(request).annotate(
            latest_validated_product_master_id=Subquery(latest_master.values('pk')[:1]),
        )

    def get_list_display(self, request):
        columns = super().get_list_display(request)
        if not self.can_view_from_addresses(request):
            return tuple(column for column in columns if column != 'from_addresses')
        return columns

    def from_addresses_url(self, obj):
        if not obj.linked_client_id or not obj.linked_client.can_quote:
            return None
        url = reverse('admin:locations_fromaddress_changelist', current_app=self.admin_site.name)
        return f'{url}?{urlencode({"customer": obj.pk})}'

    @admin.display(description='Addresses')
    def from_addresses(self, obj):
        url = self.from_addresses_url(obj)
        return format_html('<a href="{}">View</a>', url) if url else None

    @admin.display(description='View Products', ordering='linked_client__code')
    def freight_account(self, obj):
        if not obj.linked_client_id or not obj.linked_client.can_quote:
            return None
        url = self.product_master_review_url(obj)
        if url:
            return format_html('<a href="{}">Review Products</a>', url)

    @admin.display(description='Commercial Customer', ordering='commercial_section__commercial_customer__name')
    def commercial_customer(self, obj):
        section = getattr(obj, 'commercial_section', None)
        if section is not None:
            group = section.commercial_customer
            return format_html('<a href="{}">{}</a>',
                               reverse('admin:clients_commercialcustomer_change', args=[group.pk]), group.name)
        return 'Not linked'

    @admin.display(description='Freight Account')
    def freight_account_summary(self, obj):
        account = obj.linked_client
        enabled = account and account.can_quote
        summary = f'{account or "—"} · Quotes {"enabled" if enabled else "disabled"}'
        url = self.product_master_review_url(obj)
        if url:
            return format_html('{} · <a href="{}">Review Product Master</a>', summary, url)
        return summary

    def product_master_review_url(self, obj):
        if not obj.linked_client_id or obj.is_special or obj.code == '*':
            return None
        master_id = obj.latest_validated_product_master_id
        if master_id is None:
            return None
        return reverse(
            'admin:imports_productmaster_compare',
            args=[master_id, obj.linked_client_id], current_app=self.admin_site.name,
        )

    @admin.display(description='Active')
    def allow_quotes(self, obj):
        enabled = obj.linked_client_id and obj.linked_client.can_quote
        if obj.is_special or obj.code == '*':
            return format_html('<input type="checkbox" disabled aria-label="{}">',
                               f'Allow quotes for {obj.code}')
        return format_html(
            '<input type="checkbox" data-quoting-url="{}" aria-label="{}" {}>',
            reverse('admin:clients_customer_quoting', args=[obj.pk]),
            f'Allow quotes for {obj.code}',
            'checked' if enabled else '',
        )

    class Media:
        css = {'all': ('clients/admin/customer-profile-selection.css',)}
        js = ('clients/admin/customer-quoting.js', 'clients/admin/customer-profile-selection.js')

    @admin.display(description='Carrier profile codes')
    def carrier_profile_codes(self, obj):
        return ', '.join(sorted({str(link.carrier_service) for link in obj.list_profile_assignments})) or None

    @admin.display(description='Dimension fallback source')
    def dimension_fallback(self, obj):
        if not obj or not obj.linked_client_id:
            return self.get_empty_value_display()
        form = CustomerDimensionFallbackForm(initial={
            'dimension_fallback_source': obj.linked_client.dimension_fallback_source,
        })
        return format_html(
            '{} <button type="submit" class="button" form="customer-dimension-fallback-form">'
            'Save fallback source</button><div class="help">{}</div>',
            form['dimension_fallback_source'],
            Client._meta.get_field('dimension_fallback_source').help_text,
        )

    def has_module_permission(self, request):
        return is_django_administrator(request.user)

    def has_view_permission(self, request, obj=None):
        return is_django_administrator(request.user)

    def has_change_permission(self, request, obj=None):
        return False

    def has_manage_commercial_customer_permission(self, request):
        return self.admin_site.get_model_admin(CommercialCustomer).has_change_permission(request)

    def changelist_view(self, request, extra_context=None):
        if request.method == 'POST' and ('profile_changes' in request.POST or 'profile_operation' in request.POST):
            return self.update_profile_assignments(request)
        can_associate = 'associate_commercial_customer' in self.get_actions(request)
        if request.method == 'POST' and request.POST.get('open_commercial_association') and can_associate:
            request.POST = request.POST.copy()
            request.POST.setlist('action', ['associate_commercial_customer'])
            request.POST['index'] = '0'
            request.POST['select_across'] = '0'
        response = super().changelist_view(request, extra_context)
        if getattr(response, 'template_name', None) != self.change_list_template:
            return response
        context = response.context_data
        cl = context['cl']
        prefetch_related_objects(cl.result_list, Prefetch(
            'carrier_profile_assignments',
            queryset=CustomerCarrierProfileAssignment.objects.select_related('carrier_service__carrier'),
            to_attr='list_profile_assignments',
        ))
        if cl.is_popup:
            return response

        # The carrier selection script handles the checkboxes without Django's action bar.
        media = context['media']
        context['media'] = media['css'] + forms.Media(
            js=[path for path in media._js if path != 'admin/js/actions.js'],
        )

        profiles = assignable_profiles()
        carrier_filter = request.GET.get('carrier_filter', '')[:80]
        filtered = assignable_customers(cl.queryset)
        if carrier_filter:
            filtered = filtered.filter(carrier_code_match(carrier_filter))
        context.update(
            show_profile_toolbar=True,
            carrier_profiles=profiles,
            carriers_without_profiles=unavailable_carriers(profiles),
            profile_membership=customer_profile_membership(profiles),
            carrier_filter=carrier_filter,
            profile_filtered_customers=dict(filtered.values_list('pk', 'code')),
            profile_page_customers={obj.pk: obj.code for obj in cl.result_list if not obj.is_special and obj.code != '*'},
        )
        return response

    def update_profile_assignments(self, request):
        if not self.has_view_permission(request):
            raise PermissionDenied
        customers = assignable_customers(Customer.objects.all())
        profiles = assignable_profiles()
        page = ASSIGNMENT_PAGES[0]
        batch = 'profile_changes' in request.POST
        if batch:
            form = CustomerProfileChangesForm(customers, profiles, {
                'customers': request.POST.getlist('customers'),
                'changes': request.POST['profile_changes'],
            })
        else:
            data = request.POST.copy()
            data['operation'] = data['profile_operation']
            form = AssignProfilesForm(page, customers, profiles, data)
        params = request.GET.copy()
        if form.is_valid():
            if batch:
                changed = apply_profile_changes(form.cleaned_data['updates'], self, request)
                for assigned, action in ((True, 'added'), (False, 'removed')):
                    if changed[assigned]:
                        self.message_user(request, f'Assignments {action}: {changed[assigned]}.', messages.SUCCESS)
                if not any(changed.values()):
                    self.message_user(request, 'Assignments are already up to date.', messages.INFO)
            else:
                notify_assignment_result(self, request, form, page)
            if params.get('carrier_filter'):
                # Keep selected results visible when removing their last matching carrier.
                params['profile_review'] = ','.join(str(customer.pk) for customer in form.cleaned_data['customers'])
        else:
            for error in form.errors.values():
                for message in error:
                    self.message_user(request, message, messages.ERROR)
        url = reverse('admin:clients_customer_changelist')
        return HttpResponseRedirect(f'{url}?{params.urlencode()}' if params else url)

    @admin.action(permissions=['manage_commercial_customer'], description='Set commercial group')
    @transaction.atomic
    def associate_commercial_customer(self, request, queryset):
        return_url = request.get_full_path()
        in_dialog = request.headers.get('X-Commercial-Group-Dialog') == '1'
        submitted = 'association_token' in request.POST
        selected_ids = queryset.order_by().values('pk')
        customers_query = Customer.objects.filter(pk__in=selected_ids).exclude(is_special=True).exclude(code='*')
        sections_query = CustomerSection.objects.filter(source_customer_id__in=customers_query.values('pk'))
        if submitted:
            customers_query = customers_query.select_for_update()
            sections_query = sections_query.select_for_update(of=('self',))
        customers = list(customers_query.order_by('pk'))
        if not customers:
            message = 'Select at least one customer that can be added to a commercial group.'
            if in_dialog:
                return JsonResponse({'error': message}, status=400)
            self.message_user(request, message, messages.WARNING)
            return HttpResponseRedirect(return_url)
        sections = {section.source_customer_id: section for section in
                    sections_query.select_related('commercial_customer').order_by('source_customer_id')}
        rows = [(customer, sections.get(customer.pk)) for customer in customers]
        snapshot = [str(request.user.pk), [
            [customer.pk, section.commercial_customer_id if section else None] for customer, section in rows
        ]]
        form = CommercialAssociationForm(initial={'association_token': signing.dumps(snapshot, salt=COMMERCIAL_ASSOCIATION_SALT)})
        review_error = None
        if submitted:
            try:
                reviewed = signing.loads(request.POST.get('association_token', ''), salt=COMMERCIAL_ASSOCIATION_SALT)
            except signing.BadSignature:
                reviewed = None
            if reviewed != snapshot:
                review_error = 'The selection or its current groups changed. Review the customers and confirm again.'
            else:
                form = CommercialAssociationForm(request.POST)
                if form.is_valid():
                    target = form.cleaned_data['commercial_customer']
                    moves = any(section and section.commercial_customer_id != getattr(target, 'pk', None)
                                for section in sections.values())
                    if moves and not form.cleaned_data['confirm_moves']:
                        form.add_error('confirm_moves', 'Confirm the move to change the current commercial group.')
                    elif target is None:
                        target, created = CommercialCustomer.objects.get_or_create(
                            code=form.cleaned_data['new_code'], defaults={'name': form.cleaned_data['new_name']},
                        )
                        if created:
                            self.admin_site.get_model_admin(CommercialCustomer).log_addition(
                                request, target, 'Created from Customers.',
                            )
                        else:
                            form.add_error('new_code', 'This code already exists. Select that group or use another code.')
                    if not form.errors:
                        changed = 0
                        for customer, section in rows:
                            if section is None:
                                CustomerSection.objects.create(source_customer=customer, commercial_customer=target)
                            elif section.commercial_customer_id != target.pk:
                                section.commercial_customer = target
                                section.save(update_fields=['commercial_customer'])
                            else:
                                continue
                            self.log_change(request, customer, f'Associated with commercial customer {target}.')
                            changed += 1
                        message = (
                            f'Commercial group set to {target.name} for {changed} customer(s).'
                            if changed else f'The selected customers are already in {target.name}.'
                        )
                        self.message_user(request, message, messages.SUCCESS)
                        if in_dialog:
                            return JsonResponse({'redirect': return_url})
                        return HttpResponseRedirect(return_url)
        template = 'commercial_group_form.html' if in_dialog else 'associate_commercial_customer.html'
        response = TemplateResponse(request, f'admin/clients/customer/{template}', {
            **({} if in_dialog else self.admin_site.each_context(request)),
            'title': 'Set commercial group',
            'form': form,
            'rows': rows,
            'has_linked_rows': bool(sections),
            'skipped': queryset.count() - len(customers),
            'return_url': return_url,
            'review_error': review_error,
            'action_checkbox_name': ACTION_CHECKBOX_NAME,
            'show_create_fields': bool(form['new_code'].value() or form['new_name'].value()),
        })
        if in_dialog:
            response.headers['X-Commercial-Group-Dialog'] = '1'
        return response

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        if obj:
            if self.can_view_from_addresses(request):
                context['from_addresses_url'] = self.from_addresses_url(obj)
            options = customer_calculator_options(obj)
            general = general_calculator_options()
            context['general_calculator_options'] = general
            context['display_calculator_options'] = general if options.use_general_defaults else options
            if not obj.is_special and obj.code != '*' and request.user.has_perm('clients.change_freightcalculator'):
                context['calculator_options_form'] = CustomerCalculatorOptionsForm(instance=options, account=obj.linked_client)
        return super().render_change_form(request, context, add, change, form_url, obj)

    def get_urls(self):
        assignment_urls = [
            path(f'{page.slug}/', self.admin_site.admin_view(self.profile_assignments_view),
                 {'page': page}, name=page.url_name)
            for page in ASSIGNMENT_PAGES
        ]
        return assignment_urls + [
            path('commercial-group/', self.admin_site.admin_view(self.commercial_group_view),
                 name='clients_customer_commercial_group'),
            path('import/', self.admin_site.admin_view(self.import_view),
                 name='clients_customer_import'),
            path('<int:customer_id>/quoting/', self.admin_site.admin_view(self.quoting_view),
                 name='clients_customer_quoting'),
            path('<int:customer_id>/dimension-fallback/',
                 self.admin_site.admin_view(self.dimension_fallback_view),
                 name='clients_customer_dimension_fallback'),
            path('<int:customer_id>/calculator-options/',
                 self.admin_site.admin_view(self.calculator_options_view),
                 name='clients_customer_calculator_options'),
        ] + super().get_urls()

    def commercial_group_view(self, request):
        if not self.has_manage_commercial_customer_permission(request):
            raise PermissionDenied
        if request.method not in ('GET', 'HEAD'):
            return HttpResponseNotAllowed(['GET', 'HEAD'])
        return HttpResponseRedirect(reverse(f'{self.admin_site.name}:clients_commercialcustomer_changelist'))

    def profile_assignments_view(self, request, page):
        if page.by_customer:
            if not self.has_view_permission(request):
                raise PermissionDenied
            if request.method not in ('GET', 'HEAD'):
                return HttpResponseNotAllowed(['GET', 'HEAD'])
            params = QueryDict(mutable=True)
            if request.GET.get('search'):
                params['q'] = request.GET['search'][:200]
            if request.GET.get('carrier_filter'):
                params['carrier_filter'] = request.GET['carrier_filter'][:80]
            url = reverse('admin:clients_customer_changelist')
            return HttpResponseRedirect(f'{url}?{params.urlencode()}' if params else url)
        return carrier_profile_assignment_view(self, request, page)

    @transaction.atomic
    def calculator_options_view(self, request, customer_id):
        if not self.has_view_permission(request) or not request.user.has_perm('clients.change_freightcalculator'):
            raise PermissionDenied
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        customer = get_object_or_404(Customer.objects.select_for_update(), pk=customer_id)
        if customer.is_special or customer.code == '*':
            raise Http404
        account = None
        if customer.linked_client_id:
            account = Client.objects.select_for_update().get(pk=customer.linked_client_id)
        form = CustomerCalculatorOptionsForm(
            request.POST, instance=customer_calculator_options(customer), account=account,
        )
        if form.is_valid():
            changed_fields = set(form.changed_data)
            if 'residential_fee_by_default' in changed_fields:
                account.residential_fee_by_default = form.cleaned_data['residential_fee_by_default']
                account.save(update_fields=['residential_fee_by_default', 'updated_at'])
            if changed_fields - {'residential_fee_by_default'}:
                form.save()
            if changed_fields:
                self.log_change(request, customer, self.construct_change_message(request, form, None))
            self.message_user(request, 'Calculator options saved.', messages.SUCCESS)
        else:
            for field, errors in form.errors.items():
                label = form[field].label if field in form.fields else 'Calculator options'
                self.message_user(request, f'{label}: {" ".join(errors)}', messages.ERROR)
        return HttpResponseRedirect(reverse('admin:clients_customer_change', args=[customer.pk]))

    @transaction.atomic
    def dimension_fallback_view(self, request, customer_id):
        if not is_django_administrator(request.user):
            raise PermissionDenied
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        customer = get_object_or_404(Customer.objects.select_for_update(), pk=customer_id)
        if not customer.linked_client_id:
            raise Http404
        form = CustomerDimensionFallbackForm(request.POST)
        if form.is_valid():
            account = Client.objects.select_for_update().get(pk=customer.linked_client_id)
            source = form.cleaned_data['dimension_fallback_source']
            if account.dimension_fallback_source != source:
                account.dimension_fallback_source = source
                account.save(update_fields=['dimension_fallback_source', 'updated_at'])
                self.log_change(
                    request, customer,
                    f'Dimension fallback source set to {account.get_dimension_fallback_source_display()}.',
                )
            self.message_user(request, 'Dimension fallback source saved.', messages.SUCCESS)
        else:
            self.message_user(request, form.errors['dimension_fallback_source'][0], messages.ERROR)
        return HttpResponseRedirect(reverse('admin:clients_customer_change', args=[customer.pk]))

    def quoting_view(self, request, customer_id):
        if not is_django_administrator(request.user):
            raise PermissionDenied('Changing quoting permission requires an administrator.')
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        value = request.POST.get('enabled')
        if value not in ('yes', 'no'):
            return HttpResponseBadRequest('Choose whether to allow quotes.')
        customer = get_object_or_404(Customer, pk=customer_id)
        enabled = value == 'yes'
        try:
            set_calculator_quoting(customer.pk, enabled)
            status = 'enabled' if enabled else 'disabled'
            self.log_change(request, customer, f'Quotes {status} for {customer.code}.')
            if enabled:
                message = f'{customer.code} is now active in the calculator and can request quotes.'
            else:
                message = f'{customer.code} is now inactive in the calculator and cannot request quotes.'
            self.message_user(request, message, messages.SUCCESS)
        except CalculatorCustomerConflict as exc:
            self.message_user(request, exc.messages[0], messages.ERROR)
        except Customer.DoesNotExist as exc:
            raise Http404 from exc
        if request.POST.get('from_list') == 'yes':
            url = reverse('admin:clients_customer_changelist')
            query = QueryDict(request.POST.get('list_query', '')).urlencode()
            return HttpResponseRedirect(f'{url}?{query}' if query else url)
        return HttpResponseRedirect(reverse('admin:clients_customer_change', args=[customer.pk]))

    def import_view(self, request):
        if not is_django_administrator(request.user):
            raise PermissionDenied('Customer imports require an administrator.')
        preview, token, error, filename = None, None, None, None
        form = CustomerUploadForm()
        if request.method == 'POST' and request.POST.get('action') == 'validate':
            form = CustomerUploadForm(request.POST, request.FILES)
            if form.is_valid():
                upload = form.cleaned_data['file']
                filename = Path(upload.name).name
                content = upload.read()
                try:
                    preview = preview_customers(content)
                    directory = Path(tempfile.gettempdir()) / 'calculator_customer_previews'
                    directory.mkdir(mode=0o700, exist_ok=True)
                    name = f'{uuid.uuid4().hex}.xls'
                    (directory / name).write_bytes(content)
                    token = signing.dumps({
                        'file': name, 'filename': filename,
                        'user': request.user.pk, 'sha256': hashlib.sha256(content).hexdigest(),
                        'state': master_state_digest(),
                    }, salt='customer-import-preview')
                    logger.info('Customer XLS validated: user=%s filename=%s sha256=%s rows=%s invalid=%s duplicates=%s',
                                request.user.pk, filename, hashlib.sha256(content).hexdigest(),
                                preview.total_rows, len(preview.errors), len(preview.duplicates))
                except CustomerImportError as exc:
                    error = str(exc)
                    logger.warning('Customer XLS validation failed: user=%s filename=%s reason=%s',
                                   request.user.pk, filename, error)
        elif request.method == 'POST' and request.POST.get('action') == 'import':
            try:
                payload = signing.loads(request.POST.get('token', ''),
                                        salt='customer-import-preview', max_age=1800)
                if payload['user'] != request.user.pk:
                    raise CustomerImportError('This preview belongs to another user.')
                name = payload['file']
                if Path(name).name != name or not name.endswith('.xls'):
                    raise CustomerImportError('Invalid preview reference.')
                source = Path(tempfile.gettempdir()) / 'calculator_customer_previews' / name
                content = source.read_bytes()
                history = import_customers(
                    content, filename=payload['filename'], actor=request.user,
                    expected_digest=payload['sha256'], expected_state=payload['state'],
                    request=request,
                )
                source.unlink(missing_ok=True)
                self.message_user(request, f'Imported {history.created_count} new and '
                                  f'{history.updated_count} changed Customers.', messages.SUCCESS)
                return HttpResponseRedirect(reverse('admin:clients_customer_changelist'))
            except (CustomerImportError, signing.BadSignature, KeyError, OSError) as exc:
                error = str(exc)
        context = {
            **self.admin_site.each_context(request), 'opts': self.model._meta,
            'title': 'Import Customers', 'form': form, 'preview': preview,
            'token': token, 'error': error, 'filename': filename,
        }
        return TemplateResponse(request, 'admin/clients/customer/import.html', context)


@admin.register(CustomerImport)
class CustomerImportAdmin(admin.ModelAdmin):
    list_display = ('filename', 'uploaded_at', 'uploaded_by', 'total_rows',
                    'created_count', 'updated_count', 'unchanged_count', 'missing_count', 'status')
    readonly_fields = ('filename', 'source_file', 'sha256', 'uploaded_at',
                       'uploaded_by', 'total_rows', 'created_count', 'updated_count',
                       'unchanged_count', 'missing_count', 'invalid_count',
                       'duplicate_count', 'special_count', 'status', 'details')
    fields = readonly_fields

    def get_model_perms(self, request):
        # Customer import history is linked from Import Centre.
        return {}

    def has_module_permission(self, request):
        return is_django_administrator(request.user)

    def has_view_permission(self, request, obj=None):
        return is_django_administrator(request.user)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# Commercial groupings never create or enable Calculator Clients.
class CommercialCustomerCodeWidget(AutocompleteSelectMultiple):
    def get_url(self):
        return reverse(f'{self.admin_site.name}:clients_commercialcustomer_code_search')


class CommercialCustomerCodeSearch(AutocompleteJsonView):
    def process_request(self, request):
        return (
            request.GET.get('term', ''),
            self.admin_site.get_model_admin(Customer),
            CustomerSection._meta.get_field('source_customer'),
            'pk',
        )

    def get_queryset(self):
        return super().get_queryset().filter(is_special=False).select_related(
            'commercial_section__commercial_customer',
        )

    def serialize_result(self, obj, to_field_name):
        result = super().serialize_result(obj, to_field_name)
        section = getattr(obj, 'commercial_section', None)
        if section:
            result['text'] = f'{obj} (linked to {section.commercial_customer.code})'
            result['disabled'] = True
        return result


class CustomerLinksToRemoveField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, section):
        return f'Unlink {section.source_customer}'


class CommercialCustomerAdminForm(forms.ModelForm):
    customer_links_to_remove = CustomerLinksToRemoveField(
        label='Unlink customer codes',
        queryset=CustomerSection.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    customer_codes_to_add = forms.ModelMultipleChoiceField(
        label='Add customer codes',
        queryset=Customer.objects.filter(is_special=False),
        required=False,
        widget=CommercialCustomerCodeWidget(
            CustomerSection._meta.get_field('source_customer'), admin.site,
            attrs={'data-placeholder': 'Search by code or name'},
        ),
        help_text='Select one or more codes, then click Save.',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields.get('customer_links_to_remove')
        if field is None:
            return
        if self.instance.pk:
            field.queryset = self.instance.sections.select_related('source_customer')
        if field.queryset.exists():
            field.help_text = 'Tick the codes you want to unlink, then click Save.'
        else:
            field.help_text = 'No customer codes linked.'

    def clean_customer_codes_to_add(self):
        selected = self.cleaned_data['customer_codes_to_add']
        # The admin saves the form in a transaction. Lock the source customers
        # before checking links so simultaneous additions are checked in order.
        customers = list(selected.select_for_update().order_by('pk'))
        existing = {
            section.source_customer_id: section
            for section in CustomerSection.objects.filter(source_customer__in=customers)
            .select_related('commercial_customer')
        }
        new_customers = []
        for customer in customers:
            section = existing.get(customer.pk)
            if section is None:
                new_customers.append(customer)
            elif section.commercial_customer_id != self.instance.pk:
                raise forms.ValidationError(
                    '%(code)s is already linked to %(commercial_code)s.',
                    params={'code': customer.code, 'commercial_code': section.commercial_customer.code},
                )
        return new_customers


@admin.register(CommercialCustomer)
class CommercialCustomerAdmin(admin.ModelAdmin):
    form = CommercialCustomerAdminForm
    change_form_template = 'admin/clients/commercialcustomer/change_form.html'
    add_form_template = change_form_template
    list_display = ('code', 'name', 'section_count')
    list_display_links = ('code', 'name')
    search_fields = ('code', 'name')
    fieldsets = (
        (None, {'fields': ('code', 'name')}),
        ('Linked customer codes', {'fields': ('customer_links_to_remove', 'customer_codes_to_add')}),
    )

    def get_model_perms(self, request):
        return {}

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {'title': 'Comercial Groups', **(extra_context or {})})

    def get_urls(self):
        return [
            path(
                'customer-code-search/',
                self.admin_site.admin_view(CommercialCustomerCodeSearch.as_view(admin_site=self.admin_site)),
                name='clients_commercialcustomer_code_search',
            ),
            path(
                '<int:object_id>/delete-group/', self.admin_site.admin_view(self.delete_group),
                name='clients_commercialcustomer_delete_group',
            ),
        ] + super().get_urls()

    def delete_group(self, request, object_id):
        if not is_django_administrator(request.user):
            raise PermissionDenied
        if request.method not in {'GET', 'POST'}:
            return HttpResponseNotAllowed(['GET', 'POST'])

        groups = self.get_queryset(request)
        if request.method == 'POST':
            with transaction.atomic():
                group = get_object_or_404(groups.select_for_update(), pk=object_id)
                group_label = str(group)
                group.sections.all().delete()
                self.log_deletions(request, [group])
                group.delete()
            self.message_user(request, f'Commercial group {group_label} deleted. Customers were kept.')
            return HttpResponseRedirect(reverse(f'{self.admin_site.name}:clients_commercialcustomer_changelist'))

        group = get_object_or_404(groups, pk=object_id)
        change_url = reverse(f'{self.admin_site.name}:clients_commercialcustomer_change', args=[group.pk])
        request.current_app = self.admin_site.name
        return TemplateResponse(request, 'admin/clients/commercialcustomer/delete_group.html', {
            **self.admin_site.each_context(request),
            'title': 'Delete commercial group',
            'group': group,
            'customer_count': group.sections.count(),
            'cancel_url': change_url,
        })

    def render_change_form(self, request, context, *args, **kwargs):
        context.update(
            show_save_and_continue=False,
            show_save_and_add_another=False,
            commercial_groups_url=reverse(f'{self.admin_site.name}:clients_commercialcustomer_changelist'),
            can_view_linked_customers=self.admin_site.get_model_admin(Customer).has_view_permission(request),
            can_delete_commercial_group=is_django_administrator(request.user),
        )
        return super().render_change_form(request, context, *args, **kwargs)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        form.unlinked_customer_codes = []
        selected_links = form.cleaned_data['customer_links_to_remove']
        for section in selected_links.select_for_update(of=('self',)).order_by('pk'):
            form.unlinked_customer_codes.append(str(section.source_customer))
            section.delete()
        for customer in form.cleaned_data['customer_codes_to_add']:
            CustomerSection.objects.create(commercial_customer=form.instance, source_customer=customer)

    def construct_change_message(self, request, form, formsets, add=False):
        message = super().construct_change_message(request, form, formsets, add)
        for customer_code in form.unlinked_customer_codes:
            message.append({'deleted': {'name': 'customer code link', 'object': customer_code}})
        return message

    def has_module_permission(self, request):
        return is_django_administrator(request.user)

    def has_view_permission(self, request, obj=None):
        return is_django_administrator(request.user)

    def has_add_permission(self, request):
        return is_django_administrator(request.user)

    def has_change_permission(self, request, obj=None):
        return is_django_administrator(request.user)

    def has_delete_permission(self, request, obj=None):
        return False  # Require the dedicated group confirmation page.

    @admin.display(description='Sections')
    def section_count(self, obj):
        return obj.sections.count()


@admin.register(CustomerSection)
class CustomerSectionAdmin(admin.ModelAdmin):
    list_display = ('source_customer', 'commercial_customer', 'created_at')
    list_select_related = ('source_customer', 'commercial_customer')
    search_fields = ('source_customer__code', 'commercial_customer__code')
    readonly_fields = ('created_at', 'unlink_customer_code')

    @admin.display(description='Unlink customer code')
    def unlink_customer_code(self, obj):
        if not obj or not obj.pk:
            return None
        url = reverse(
            f'{self.admin_site.name}:clients_commercialcustomer_change',
            args=[obj.commercial_customer_id],
        )
        return format_html(
            '<a href="{}#id_customer_links_to_remove">Unlink {} in {}</a>',
            url, obj.source_customer.code, obj.commercial_customer.code,
        )

    def has_module_permission(self, request):
        return False

    def has_view_permission(self, request, obj=None):
        return is_django_administrator(request.user)

    def has_add_permission(self, request):
        return is_django_administrator(request.user)

    def has_change_permission(self, request, obj=None):
        return is_django_administrator(request.user)

    def has_delete_permission(self, request, obj=None):
        return False  # Explicit reassignment rather than silent deletion.
