from datetime import timedelta

from django.contrib import admin
from django.utils import timezone

from .models import CalculationAttempt


@admin.register(CalculationAttempt)
class CalculationAttemptAdmin(admin.ModelAdmin):
    list_display = (
        'created_at', 'outcome', 'client_code', 'destination', 'stage',
        'error_type', 'error_message', 'rate_count', 'duration_ms', 'version', 'reference',
    )
    list_filter = ('outcome', 'client_code', 'created_at')
    search_fields = ('reference', 'client_code', 'destination', 'error_message')
    list_per_page = 50

    def get_queryset(self, request):
        return super().get_queryset(request).filter(
            created_at__gte=timezone.now() - timedelta(days=7),
        )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
