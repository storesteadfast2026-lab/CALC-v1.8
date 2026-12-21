from django.contrib import admin
from django.core.exceptions import PermissionDenied

from apps.carriers.admin_labels import (
    CarrierRecordTitleMixin,
    CarrierServiceLabelMixin,
    CarrierServiceNameFilter,
    carrier_service_label,
)
from config.admin_widgets import NumericUnitAdminMixin

from .models import FreightZone, FreightRate, CarrierTailgateCharge, CarrierOverlengthBreak

@admin.register(FreightZone)
class FreightZoneAdmin(CarrierRecordTitleMixin, CarrierServiceLabelMixin, admin.ModelAdmin):
    change_form_template = 'admin/rates/freightzone/change_form.html'
    list_display = ('carrier_service_display', 'suburb', 'state', 'postcode', 'zone', 'subzone', 'area')
    list_display_links = None
    list_filter = ('state', ('carrier_service', CarrierServiceNameFilter))
    search_fields = ('suburb', 'postcode', 'zone', 'carrier_service__carrier__name')
    exclude = ('client',)
    readonly_fields = (*list_display, 'lookup_key_suburb', 'lookup_key_postcode', 'source_row')

    def carrier_record_title(self, obj):
        return f'{carrier_service_label(obj.carrier_service)} {obj.suburb}, {obj.state} → {obj.zone}'

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

@admin.register(FreightRate)
class FreightRateAdmin(CarrierRecordTitleMixin, CarrierServiceLabelMixin, NumericUnitAdminMixin, admin.ModelAdmin):
    numeric_units = dict.fromkeys((
        'minimum_charge', 'basic_charge', 'per_subsequent_basic', 'per_kg',
        'overweight_charge', 'remote_charge', 'offshore_charge', 'overlength_charge',
    ), '$')

    def has_module_permission(self, request):
        return False

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def change_view(self, request, object_id, form_url='', extra_context=None):
        raise PermissionDenied

    list_display = ('client', 'carrier_service_display', 'zone', 'subzone', 'area', 'weight_break', 'freight_type', 'minimum_charge', 'basic_charge')
    list_display_links = None
    list_filter = ('client', ('carrier_service', CarrierServiceNameFilter), 'zone', 'freight_type')
    search_fields = ('lookup_key', 'zone', 'area', 'carrier_service__carrier__name')

    def carrier_record_title(self, obj):
        return f'{obj.client.code} · {carrier_service_label(obj.carrier_service)} · {obj.zone} · {obj.weight_break}'

class CarrierChargeAdmin(NumericUnitAdminMixin, admin.ModelAdmin):
    # Carriers uses these registered admins for forms, permissions and audit logs.
    def has_module_permission(self, request):
        return False

    def get_urls(self):
        return []


@admin.register(CarrierTailgateCharge)
class CarrierTailgateChargeAdmin(CarrierChargeAdmin):
    numeric_units = dict.fromkeys(('minimum_charge', 'per_subsequent_charge', 'hand_unload_charge'), '$')

@admin.register(CarrierOverlengthBreak)
class CarrierOverlengthBreakAdmin(CarrierChargeAdmin):
    numeric_units = {'length_from_m': 'm', 'length_to_m': 'm', 'charge': '$'}
