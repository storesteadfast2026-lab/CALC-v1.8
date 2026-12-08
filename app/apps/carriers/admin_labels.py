from django.contrib import admin
from django.db.models import Value
from django.db.models.functions import Coalesce, Lower, NullIf


def carrier_service_label(service):
    return f'{service.carrier} · {service.service_code}'


def carrier_service_ordering(prefix=''):
    carrier_name = Coalesce(NullIf(f'{prefix}carrier__name', Value('')), f'{prefix}carrier__code')
    return Lower(carrier_name), Lower(f'{prefix}service_code'), 'pk'


class CarrierServiceNameFilter(admin.RelatedFieldListFilter):
    def field_choices(self, field, request, model_admin):
        services = (
            field.remote_field.model._default_manager.select_related('carrier')
            .order_by(*carrier_service_ordering())
        )
        return [(service.pk, carrier_service_label(service)) for service in services]


class CarrierRecordTitleMixin:
    change_form_template = 'admin/carrier_named_change_form.html'

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        if obj is not None:
            context['subtitle'] = self.carrier_record_title(obj)
        return super().render_change_form(request, context, add, change, form_url, obj)


class CarrierServiceLabelMixin:
    @admin.display(description='Carrier service', ordering='carrier_service__carrier__name')
    def carrier_service_display(self, obj):
        return carrier_service_label(obj.carrier_service)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('carrier_service__carrier')

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        field = super().formfield_for_foreignkey(db_field, request, **kwargs)
        if db_field.name == 'carrier_service' and field is not None:
            field.queryset = field.queryset.select_related('carrier').order_by(*carrier_service_ordering())
            field.label_from_instance = carrier_service_label
        return field
