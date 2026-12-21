from django.core.serializers.json import DjangoJSONEncoder
from django.db import models


class CalculationAttempt(models.Model):
    class Outcome(models.TextChoices):
        CALCULATED = 'calculated', 'Calculated'
        NO_RATES = 'no_rates', 'No rates'
        INVALID = 'invalid', 'Invalid request'
        DENIED = 'denied', 'Access denied'
        ERROR = 'error', 'Internal error'

    reference = models.UUIDField(unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    version = models.CharField(max_length=32)
    client_code = models.CharField(max_length=64, blank=True)
    username = models.CharField(max_length=150, blank=True)
    origin = models.CharField(max_length=270, blank=True)
    trace = models.JSONField(default=list, blank=True, encoder=DjangoJSONEncoder)
    destination = models.CharField(max_length=160, blank=True)
    outcome = models.CharField(max_length=16, choices=Outcome.choices)
    stage = models.CharField(max_length=32)
    duration_ms = models.PositiveIntegerField()
    rate_count = models.PositiveIntegerField(default=0)
    error_type = models.CharField(max_length=100, blank=True)
    error_message = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ('-created_at', '-pk')
        verbose_name_plural = 'User Calculations History'

    def __str__(self):
        return str(self.reference)
