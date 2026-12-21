from django.contrib import admin

from .models import SavedEstimate


@admin.register(SavedEstimate)
class SavedEstimateAdmin(admin.ModelAdmin):
    change_form_template = 'admin/saved_estimates/savedestimate/change_form.html'
    list_display = (
        'reference',
        'client',
        'destination_label',
        'best_estimate_ex_gst',
        'valid_from',
        'valid_until',
        'created_by_label',
        'created_at',
    )
    list_display_links = ('reference',)
    list_filter = ('client', 'valid_until', 'created_at', 'schema_version')
    search_fields = (
        'reference',
        'client__code',
        'client__name',
        'created_by_label',
        'destination_label',
    )
    actions = None
    fieldsets = (
        (None, {'fields': ('reference', 'client', 'created_by_label', 'created_at', ('valid_from', 'valid_until'))}),
        ('Shipment', {'fields': ('origin', 'destination_label', 'total_weight_kg', 'total_cubic_m3',
                                 'best_estimate_ex_gst')}),
    )
    readonly_fields = (
        'reference', 'client', 'created_by_label', 'created_at', 'valid_from', 'valid_until',
        'origin', 'destination_label', 'total_weight_kg', 'total_cubic_m3', 'best_estimate_ex_gst',
    )

    @admin.display(description='From address', empty_value='—')
    def origin(self, obj):
        return (obj.input_snapshot.get('from_address') or {}).get('name')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        context['show_delete'] = False
        return super().render_change_form(request, context, add, change, form_url, obj)
