from django.contrib import admin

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
    list_display = ('client', 'carrier_service_display', 'suburb', 'state', 'postcode', 'zone', 'subzone', 'area')
    list_filter = ('client', 'state', ('carrier_service', CarrierServiceNameFilter))
    search_fields = ('suburb', 'postcode', 'zone', 'carrier_service__carrier__name')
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

    list_display = ('client', 'carrier_service_display', 'zone', 'subzone', 'area', 'weight_break', 'freight_type', 'minimum_charge', 'basic_charge')
    list_filter = ('client', ('carrier_service', CarrierServiceNameFilter), 'zone', 'freight_type')
    search_fields = ('lookup_key', 'zone', 'area', 'carrier_service__carrier__name')

    def carrier_record_title(self, obj):
        return f'{obj.client.code} · {carrier_service_label(obj.carrier_service)} · {obj.zone} · {obj.weight_break}'

@admin.register(CarrierTailgateCharge)
class CarrierTailgateChargeAdmin(CarrierRecordTitleMixin, NumericUnitAdminMixin, admin.ModelAdmin):
    numeric_units = dict.fromkeys(('minimum_charge', 'per_subsequent_charge', 'hand_unload_charge'), '$')
    list_display = ('client', 'carrier', 'minimum_charge', 'per_subsequent_charge', 'hand_unload_charge')
    list_filter = ('client', 'carrier')

    def carrier_record_title(self, obj):
        return f'{obj.client.code} · {obj.carrier} · Tailgate'

@admin.register(CarrierOverlengthBreak)
class CarrierOverlengthBreakAdmin(CarrierRecordTitleMixin, NumericUnitAdminMixin, admin.ModelAdmin):
    numeric_units = {'length_from_m': 'm', 'length_to_m': 'm', 'charge': '$'}
    list_display = ('client', 'carrier', 'tier', 'length_from_m', 'length_to_m', 'charge')
    list_filter = ('client', 'carrier')

    def carrier_record_title(self, obj):
        return f'{obj.client.code} · {obj.carrier} · Overlength {obj.tier}'
