from collections import defaultdict
from decimal import Decimal
from re import fullmatch
from urllib.parse import urlencode, urlsplit

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.templatetags.admin_list import result_headers
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.db import IntegrityError, router, transaction
from django.forms import TextInput, modelform_factory
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.urls import path, reverse
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.csrf import csrf_protect

from apps.authentication_gateway.services import is_django_administrator
from apps.clients.models import Client, Customer, CustomerCarrierProfileAssignment
from apps.freight.services.calculator import _is_teamtas_general_code
from apps.imports.services.ratecard_operational import get_operational_pair
from config.admin_widgets import NumericUnitAdminMixin, NumericUnitInput

from .admin_labels import (
    CarrierRecordTitleMixin,
    CarrierServiceLabelMixin,
    carrier_service_label,
    carrier_service_ordering,
)
from .models import Carrier, CarrierGeneralSettings, CarrierService, ClientCarrierConfig
from .charge_workspace import CarrierCharges


@admin.register(CarrierGeneralSettings)
class CarrierGeneralSettingsAdmin(NumericUnitAdminMixin, admin.ModelAdmin):
    fields = ('cubic_dimension_confirmation_factor', 'dimension_fallback_source')
    numeric_units = {'cubic_dimension_confirmation_factor': '×'}

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        return HttpResponseRedirect(reverse('admin:carriers_carriergeneralsettings_change', args=[1]))

    def has_module_permission(self, request):
        return is_django_administrator(request.user)

    def has_view_permission(self, request, obj=None):
        return is_django_administrator(request.user)

    def has_change_permission(self, request, obj=None):
        return is_django_administrator(request.user)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class CarrierRowForm(forms.ModelForm):
    class Meta:
        model = Carrier
        fields = ('code', 'name', 'active', 'residential_fee')
        widgets = {
            'code': TextInput(attrs={'class': 'carrier-field'}),
            'name': TextInput(attrs={'class': 'carrier-field'}),
            'residential_fee': forms.NumberInput(attrs={'class': 'carrier-field', 'min': '0'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound and self.add_prefix('residential_fee') not in self.data:
            self.fields['residential_fee'].disabled = True


ServiceRowForm = modelform_factory(
    CarrierService, fields=('service_code', 'service_name', 'active'),
    widgets={field: TextInput(attrs={'class': 'carrier-field'}) for field in ('service_code', 'service_name')},
)


class CarrierServiceInline(admin.TabularInline):
    model = CarrierService
    fields = ('service_code', 'service_name', 'active')
    extra = 0
    can_delete = False
    show_change_link = True


class ClientCarrierConfigInline(admin.TabularInline):
    model = ClientCarrierConfig
    fields = ('ratecard', 'fuel_levy')
    readonly_fields = fields
    extra = 0
    can_delete = False
    show_change_link = True

    def has_add_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('client', 'carrier_service__carrier')


@admin.register(Carrier)
class CarrierAdmin(admin.ModelAdmin):
    change_list_template = 'admin/carriers/carrier/change_list.html'
    list_display = ('code', 'name', 'active')
    search_fields = ('code', 'name')
    inlines = (CarrierServiceInline,)

    @method_decorator(csrf_protect)
    def changelist_view(self, request, extra_context=None):
        autosave = request.headers.get('X-Admin-Autosave') == '1'
        if autosave:
            if any(key.startswith('new-service-') for key in request.POST):
                return JsonResponse({'error': 'New services require Save.'}, status=400)
            data = request.POST.copy()
            for key in ('action', 'select_across', 'index', '_selected_action'):
                data.pop(key, None)
            data['_save'] = '1'
            request.POST = data
        response = super().changelist_view(request, extra_context)
        context = getattr(response, 'context_data', None)
        if not context or 'cl' not in context:
            return response

        changelist = context['cl']
        service_admin = self.admin_site.get_model_admin(CarrierService)
        can_edit_carriers = self.has_change_permission(request)
        can_edit_services = service_admin.has_change_permission(request)
        can_view_services = service_admin.has_view_or_change_permission(request)
        can_add_services = service_admin.has_add_permission(request)
        saving = request.method == 'POST' and '_save' in request.POST
        charges = CarrierCharges(self.admin_site, request, saving=saving and not autosave)
        if saving and not (can_edit_carriers or can_edit_services or can_add_services or charges.can_write):
            raise PermissionDenied

        carriers = list(changelist.result_list)
        selection = request.POST.get('carrier_selection', '') if saving else ''
        if not any(selection == f'carrier-{carrier.pk}' for carrier in carriers):
            selection = ''
        return_url = request.get_full_path()
        if selection:
            return_url = f'{return_url}#{selection}'

        db = router.db_for_write(Carrier)
        snapshot = None
        error = None
        try:
            with transaction.atomic(using=db):
                if saving:
                    locked = Carrier.objects.using(db).filter(pk__in=[carrier.pk for carrier in carriers])
                    locked = {carrier.pk: carrier for carrier in locked.order_by('pk').select_for_update()}
                    carriers = [locked[carrier.pk] for carrier in carriers if carrier.pk in locked]

                services_by_carrier = defaultdict(list)
                if (can_view_services or can_add_services) and carriers:
                    services = CarrierService.objects.using(db).filter(carrier_id__in=[carrier.pk for carrier in carriers])
                    services = services.order_by('carrier_id', 'service_code')
                    if saving:
                        services = services.select_for_update()
                    for service in services:
                        services_by_carrier[service.carrier_id].append(service)

                snapshot = self.row_snapshot(carriers, services_by_carrier)
                if not autosave:
                    charges.load(carriers, db)
                if saving:
                    if (not constant_time_compare(snapshot, request.POST.get('carrier_snapshot', ''))
                            or charges.is_stale()):
                        if autosave:
                            return JsonResponse({'error': 'The list changed elsewhere. Reload and review.'}, status=409)
                        self.message_user(request, 'The list changed. Review the current values and try again.', messages.WARNING)
                        return HttpResponseRedirect(return_url)
                rows, forms = self.editable_rows(
                    request, changelist, carriers, services_by_carrier, service_admin,
                    can_edit_carriers, can_edit_services, can_view_services, can_add_services, saving,
                )
                for row in rows:
                    row['charge_sections'] = charges.sections(row['object'])
                if saving:
                    valid_rows = self.validate_rows(forms, services_by_carrier)
                    if charges.is_valid() and valid_rows:
                        changed = 0
                        save_forms = [(model_admin, form) for model_admin, form, _, _ in forms]
                        for model_admin, form in save_forms + charges.bound_forms:
                            adding = form.instance.pk is None
                            if adding or form.has_changed():
                                obj = model_admin.save_form(request, form, change=not adding)
                                model_admin.save_model(request, obj, form, change=not adding)
                                model_admin.save_related(request, form, [], change=not adding)
                                message = model_admin.construct_change_message(request, form, [], add=adding)
                                if adding:
                                    model_admin.log_addition(request, obj, message)
                                else:
                                    model_admin.log_change(request, obj, message)
                                changed += 1
                        if autosave:
                            return JsonResponse({'saved': True, 'snapshot': self.row_snapshot(carriers, services_by_carrier)})
                        self.message_user(request, 'Changes saved.' if changed else 'No changes to save.', messages.SUCCESS)
                        return HttpResponseRedirect(return_url)
        except IntegrityError:
            if not saving or snapshot is None:
                raise
            error = 'A database conflict prevented saving. Review the codes and try again.'

        if autosave:
            return JsonResponse({'error': error or 'Not saved. Use Save to review validation errors.'}, status=422)
        context.update(
            carrier_rows=rows,
            carrier_headers=list(result_headers(changelist)),
            num_sorted_fields=len(changelist.get_ordering_field_columns()),
            carrier_snapshot=snapshot,
            carrier_selection=selection,
            carrier_has_forms=bool(forms or charges.forms or (can_add_services and rows) or charges.has_add_rows),
            charge_snapshot=charges.snapshot,
            carrier_save_error=error,
            carrier_form_errors=saving and not error,
        )
        self.add_configuration_links(request, rows)
        return response

    def add_configuration_links(self, request, rows):
        config_admin = self.admin_site.get_model_admin(ClientCarrierConfig)
        can_view = config_admin.has_view_or_change_permission(request)
        can_add = config_admin.has_add_permission(request)
        if not (can_view or can_add):
            return

        service_rows = {
            service['object'].pk: (row['object'].pk, service)
            for row in rows for service in row['services'] if 'object' in service
        }
        configurations = defaultdict(list)
        if can_view and service_rows:
            queryset = config_admin.get_queryset(request).filter(carrier_service_id__in=service_rows)
            for config in queryset.only('pk', 'carrier_service', 'ratecard').order_by('ratecard', 'pk'):
                if config_admin.has_view_or_change_permission(request, config):
                    configurations[config.carrier_service_id].append(config)

        for service_id, (carrier_id, service) in service_rows.items():
            query = urlencode({'_carrier_return': f'{request.get_full_path()}#carrier-{carrier_id}'})
            service['configurations'] = [
                {'object': config, 'url': f'{reverse("admin:carriers_clientcarrierconfig_change", args=[config.pk])}?{query}'}
                for config in configurations[service_id]
            ]
            if can_add and not service['configurations']:
                empty_url = reverse('admin:carriers_clientcarrierconfig_service', args=[service_id])
                service['configuration_service_url'] = f'{empty_url}?{query}'

    def editable_rows(self, request, changelist, carriers, services_by_carrier, service_admin,
                      can_edit_carriers, can_edit_services, can_view_services, can_add_services, saving):
        rows = []
        forms = []
        data = request.POST if saving else None
        draft_prefixes = defaultdict(list)
        if saving:
            for key in data:
                match = fullmatch(r'(new-service-([0-9]+)-[0-9]+)-service_code', key)
                if match:
                    if not can_add_services:
                        raise PermissionDenied
                    draft_prefixes[match[2]].append(match[1])
        has_actions = 'action_checkbox' in changelist.list_display
        for carrier in carriers:
            form = None
            if can_edit_carriers:
                form = CarrierRowForm(data, instance=carrier, prefix=f'carrier-{carrier.pk}')
                forms.append((self, form, 'code', None))
            service_rows = []
            visible_services = services_by_carrier[carrier.pk] if can_view_services else ()
            for service in visible_services:
                service_form = None
                if can_edit_services:
                    service_form = ServiceRowForm(data, instance=service, prefix=f'service-{service.pk}')
                    forms.append((service_admin, service_form, 'service_code', carrier.pk))
                service_rows.append({'object': service, 'form': service_form})
            for prefix in draft_prefixes.get(str(carrier.pk), ()):
                service_form = ServiceRowForm(
                    data, instance=CarrierService(carrier=carrier),
                    prefix=prefix, use_required_attribute=False,
                )
                forms.append((service_admin, service_form, 'service_code', carrier.pk))
                service_rows.append({'form': service_form, 'is_new': True})
            new_service = None
            if can_add_services:
                new_service = {
                    'form': ServiceRowForm(
                        prefix=f'new-service-{carrier.pk}-__index__', use_required_attribute=False,
                    ),
                    'is_new': True,
                }
            rows.append({
                'object': carrier,
                'form': form,
                'checkbox': self.action_checkbox(carrier) if has_actions else None,
                'services': service_rows,
                'new_service': new_service,
            })
        return rows, forms

    @staticmethod
    def row_snapshot(carriers, services_by_carrier):
        values = [
            (carrier.pk, carrier.code, carrier.name, carrier.active, carrier.residential_fee, [
                (service.pk, service.service_code, service.service_name, service.active)
                for service in services_by_carrier[carrier.pk]
            ])
            for carrier in carriers
        ]
        return salted_hmac('carriers.admin.changelist', repr(values)).hexdigest()

    @staticmethod
    def validate_rows(forms, services_by_carrier):
        # Keep existing codes reserved and catch duplicates introduced together.
        reserved = defaultdict(dict)
        for scope, services in services_by_carrier.items():
            reserved[scope].update((service.service_code, service.pk) for service in services)
        for _, form, field, scope in forms:
            if scope is None:
                reserved[scope][form.initial[field]] = form.instance.pk

        valid = True
        for _, form, field, scope in forms:
            if not form.is_valid():
                valid = False
                continue
            code = form.cleaned_data[field]
            owner = form.instance.pk if form.instance.pk is not None else form.prefix
            if reserved[scope].setdefault(code, owner) != owner:
                form.add_error(field, 'This code is already in use.')
                valid = False
        return valid


@admin.register(CarrierService)
class CarrierServiceAdmin(admin.ModelAdmin):
    ordering = carrier_service_ordering()
    list_display = ('carrier', 'service_code', 'service_name', 'active')
    list_filter = ('carrier', 'active')
    inlines = (ClientCarrierConfigInline,)

    def get_model_perms(self, request):
        # Manage services from the Carriers list.
        return {}


def format_percentage(value):
    return format((value * 100).normalize(), 'f')


class CarrierServiceUnitSelect(forms.Select):
    @staticmethod
    def conversion_unit(service):
        if _is_teamtas_general_code(service.carrier.code.strip().upper(), service.service_code.strip().upper()):
            return 't/m³'
        return 'kg/m³'

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if value:
            option['attrs']['data-conversion-unit'] = self.conversion_unit(value.instance)
        return option


class PercentageField(forms.DecimalField):
    widget = NumericUnitInput('%')

    def prepare_value(self, value):
        if isinstance(value, Decimal):
            return format_percentage(value)
        return value

    def to_python(self, value):
        if isinstance(value, str):
            value = value.strip()
            value = (value[1:] if value.startswith('%') else value.removesuffix('%')).strip()
        return super().to_python(value)

    def clean(self, value):
        percentage = super().clean(value)
        return percentage / 100

    def has_changed(self, initial, data):
        if isinstance(initial, Decimal):
            initial *= 100
        return super().has_changed(initial, data)


CONFIGURATION_SOURCE_REQUIRED = gettext_lazy('Add configuration requires one active Rates and Zones source account.')


class ClientCarrierConfigForm(forms.ModelForm):
    source_account = None
    extra_surcharge = PercentageField(label='Extra surcharge (%)', max_digits=10, decimal_places=4)
    uprate = PercentageField(
        label='Uprate (%)', max_digits=10, decimal_places=4,
        help_text='The adjustment applies to the full shipment.',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.carrier_service_id:
            self.fields['cubic_conversion'].widget.unit = CarrierServiceUnitSelect.conversion_unit(
                self.instance.carrier_service,
            )

    def clean(self):
        cleaned_data = super().clean()
        if not self.instance._state.adding:
            return cleaned_data
        if self.source_account is None:
            raise forms.ValidationError(CONFIGURATION_SOURCE_REQUIRED)

        self.instance.client = self.source_account
        self.instance.customer_code = self.source_account.code
        service = cleaned_data.get('carrier_service')
        if service and ClientCarrierConfig.objects.filter(
            client=self.source_account, carrier_service=service,
        ).exists():
            raise forms.ValidationError(_('A configuration already exists for this service and source.'))
        return cleaned_data

    class Media:
        js = ('js/client_carrier_config_units.js',)

    class Meta:
        model = ClientCarrierConfig
        fields = '__all__'
        widgets = {
            'carrier_service': CarrierServiceUnitSelect,
            'cubic_conversion': NumericUnitInput('kg/m³'),
            'fixed_handling_charge': NumericUnitInput('$'),
        }
        labels = {'fixed_handling_charge': 'Fixed handling charge ($)'}
        help_texts = {
            'cubic_conversion': 'Weight per cubic metre, in kilograms or tonnes depending on the service.',
        }


@admin.register(ClientCarrierConfig)
class ClientCarrierConfigAdmin(CarrierRecordTitleMixin, CarrierServiceLabelMixin, admin.ModelAdmin):
    form = ClientCarrierConfigForm
    change_form_template = 'admin/carriers/clientcarrierconfig/change_form.html'
    ordering = carrier_service_ordering('carrier_service__')
    list_display = ('carrier_service_display', 'assigned_customers', 'ratecard', 'fuel_levy', 'fuel_levy_source', 'fuel_levy_updated_at', 'cubic_conversion', 'tailgate_enabled', 'pallet_enabled', 'carton_enabled')
    list_filter = ('client', 'fuel_levy_source', 'tailgate_enabled', 'pallet_enabled', 'carton_enabled', 'zone_enabled', 'postcode_zones_enabled')
    search_fields = (
        'carrier_service__carrier__name', 'carrier_service__carrier__code',
        'carrier_service__service_code', 'ratecard',
    )

    def get_model_perms(self, request):
        return {}

    def get_urls(self):
        return [
            path('service/<int:service_id>/', self.admin_site.admin_view(self.service_configuration_view),
                 name='carriers_clientcarrierconfig_service'),
            *super().get_urls(),
        ]

    def configuration_add_url(self, service_id, return_url):
        params = {'carrier_service': service_id}
        if return_url:
            params['_carrier_return'] = return_url
        return f'{reverse("admin:carriers_clientcarrierconfig_add")}?{urlencode(params)}'

    def add_view(self, request, form_url='', extra_context=None):
        if not self.has_add_permission(request):
            raise PermissionDenied
        service_id = request.GET.get('carrier_service')
        if service_id is not None:
            if not fullmatch(r'[0-9]{1,19}', service_id):
                raise Http404
            request.configuration_service_id = get_object_or_404(CarrierService, pk=int(service_id)).pk

        candidates = Client.objects.filter(
            external_files__file_type='RATES', external_files__status='ACTIVE',
        ).order_by('pk').distinct()
        source_accounts = [account for account in candidates if get_operational_pair(account)]
        request.configuration_source_account = source_accounts[0] if len(source_accounts) == 1 else None
        return super().add_view(request, form_url, extra_context)

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        form.source_account = getattr(request, 'configuration_source_account', None)
        service_id = getattr(request, 'configuration_service_id', None)
        if service_id is not None:
            field = form.base_fields['carrier_service']
            field.initial = service_id
            field.disabled = True
        return form

    def service_configuration_view(self, request, service_id):
        if not self.has_add_permission(request):
            raise PermissionDenied
        service = get_object_or_404(CarrierService.objects.select_related('carrier'), pk=service_id)
        return_url = self.carrier_return_url(request) or reverse('admin:carriers_carrier_changelist')
        request.current_app = self.admin_site.name
        return TemplateResponse(request, 'admin/carriers/clientcarrierconfig/service.html', {
            **self.admin_site.each_context(request),
            'title': _('Configurations for %(service)s') % {'service': carrier_service_label(service)},
            'carrier_return_url': return_url,
            'configuration_add_url': self.configuration_add_url(service_id, return_url),
        })

    def carrier_return_url(self, request):
        url = request.GET.get('_carrier_return', '')
        if url.startswith(reverse('admin:carriers_carrier_changelist')):
            try:
                target = urlsplit(url)
            except ValueError:
                return None
            if target.path == reverse('admin:carriers_carrier_changelist'):
                return url
        return None

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        return_url = self.carrier_return_url(request)
        context['carrier_return_url'] = return_url
        if add and context['adminform'].form.source_account is None:
            context.update(show_save=False, show_save_and_add_another=False, show_save_and_continue=False)
        if obj and self.has_add_permission(request):
            context['configuration_add_url'] = self.configuration_add_url(obj.carrier_service_id, return_url)
        return super().render_change_form(request, context, add, change, form_url, obj)

    readonly_fields = (
        'fuel_levy_percentage', 'fuel_levy_source', 'fuel_levy_updated_at',
        'fuel_data_file', 'empty_rate_enabled',
    )
    fieldsets = (
        (None, {'fields': ('carrier_service', 'assigned_customers', 'ratecard')}),
        ('Fuel levy', {'fields': (
            'fuel_levy_percentage', 'fuel_levy_source', 'fuel_levy_updated_at', 'fuel_data_file',
        )}),
        ('Pricing and freight types', {'fields': (
            'extra_surcharge', 'uprate', 'cubic_conversion', 'pallet_enabled', 'carton_enabled',
        )}),
        ('Zone lookup', {
            'description': 'Enable the lookup fields this carrier service uses.',
            'fields': ('zone_enabled', 'subzone_enabled', 'area_enabled', 'postcode_zones_enabled'),
        }),
        ('Service charges', {'fields': ('tailgate_enabled', 'hand_unload_enabled')}),
        ('Warehouse handling', {'fields': ('fixed_handling_charge',)}),
        ('Overlength and empty rate', {
            'description': 'Empty rate is an imported flag. It is currently unused in calculations.',
            'fields': ('overlength_enabled', 'empty_rate_enabled'),
        }),
    )

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if obj is not None:
            return (*fields, 'carrier_service', 'assigned_customers')
        return fields

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj is not None:
            return fieldsets
        identity = {'fields': ('carrier_service', 'ratecard')}
        if getattr(request, 'configuration_source_account', None) is None and request.method == 'GET':
            identity['description'] = CONFIGURATION_SOURCE_REQUIRED
        return [(None, identity), *fieldsets[1:]]

    @admin.display(description='Assigned customers', empty_value='—')
    def assigned_customers(self, obj):
        assignments = CustomerCarrierProfileAssignment.objects.filter(
            profile_account_id=obj.client_id,
            carrier_service_id=obj.carrier_service_id,
        )
        codes = Customer.objects.filter(
            pk__in=assignments.values('customer_id'), is_special=False,
        ).exclude(code='*').order_by(
            'code',
        ).values_list('code', flat=True)
        return ', '.join(codes) or None

    def carrier_record_title(self, obj):
        service = obj.carrier_service
        carrier = service.carrier
        return ' · '.join(part for part in (carrier.code, carrier.name, service.service_code) if part)

    @admin.display(description='Fuel levy')
    def fuel_levy_percentage(self, obj):
        if obj is not None:
            return f'{format_percentage(obj.fuel_levy)}%'
