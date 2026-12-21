from datetime import timedelta

from django.contrib import admin
from django.urls import path
from django.utils import timezone

from .models import CalculationAttempt


@admin.register(CalculationAttempt)
class CalculationAttemptAdmin(admin.ModelAdmin):
    list_display = (
        'created_at', 'outcome', 'client_code', 'origin', 'destination', 'stage',
        'error_type', 'error_message', 'rate_count', 'duration_ms', 'version', 'reference',
    )
    search_fields = ('origin', 'destination', 'username')
    list_per_page = 25
    exclude = ('trace',)
    readonly_fields = ('reference',)

    def get_urls(self):
        return [
            path('activity/', self.admin_site.admin_view(self.activity_view),
                 name='freight_calculationattempt_activity'),
        ] + super().get_urls()

    def activity_view(self, request):
        return self.changelist_view(request, extra_context={'audit_activity': True})

    def get_queryset(self, request):
        return super().get_queryset(request).filter(
            created_at__gte=timezone.now() - timedelta(days=14),
        )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
