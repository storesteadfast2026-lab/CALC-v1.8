from decimal import Decimal
from django.core.validators import MinValueValidator
from django.db import models
from apps.clients.models import Client


DEFAULT_CUBIC_DIMENSION_CONFIRMATION_FACTOR = Decimal('10')


class CarrierGeneralSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    cubic_dimension_confirmation_factor = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        default=DEFAULT_CUBIC_DIMENSION_CONFIRMATION_FACTOR,
        validators=[MinValueValidator(Decimal('1.001'))],
        help_text=(
            'Shared by all customers and carriers. Require confirmation when the recorded '
            'product volume differs from length × width × height by this factor or more.'
        ),
    )

    dimension_fallback_source = models.CharField(
        max_length=10,
        choices=Client.DIMENSION_FALLBACK_CHOICES,
        default='NONE',
        help_text='Used when the customer selects Use general default.',
    )

    class Meta:
        verbose_name = 'General settings'
        verbose_name_plural = 'General settings'
        constraints = [models.CheckConstraint(condition=models.Q(id=1), name='one_carrier_general_settings')]

    def __str__(self):
        return 'General settings'


class Carrier(models.Model):
    """Transport provider."""
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=150, blank=True)
    active = models.BooleanField(default=True)
    residential_fee = models.DecimalField(
        max_digits=9,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text='Fixed amount added to residential quotes, excluding GST.',
    )

    class Meta:
        ordering = ['code']

    def __str__(self):
        return self.name or self.code


class CarrierService(models.Model):
    """Carrier and service combination."""
    carrier = models.ForeignKey(Carrier, on_delete=models.CASCADE, related_name='services')
    service_code = models.CharField(max_length=40)
    service_name = models.CharField(max_length=150, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        unique_together = [('carrier', 'service_code')]
        ordering = ['carrier__code', 'service_code']

    @property
    def excel_key(self):
        return f'{self.carrier.code}{self.service_code}'

    def __str__(self):
        return f'{self.carrier.code} {self.service_code}'


class ClientCarrierConfig(models.Model):
    """Per-client carrier configuration equivalent to FuelSurcharge rows.

    Most fields map to columns in FuelSurcharge G:AD.
    """
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='carrier_configs')
    carrier_service = models.ForeignKey(CarrierService, on_delete=models.CASCADE)
    customer_code = models.CharField(max_length=30, default='STH')
    ratecard = models.CharField(max_length=80, blank=True)
    fuel_levy = models.DecimalField(max_digits=10, decimal_places=6, default=Decimal('0'))
    fuel_levy_source = models.CharField(max_length=30, default='LEGACY_WORKBOOK')
    fuel_levy_updated_at = models.DateTimeField(null=True, blank=True)
    fuel_data_file = models.ForeignKey(
        'imports.ExternalDataFile',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='carrier_configs',
    )
    extra_surcharge = models.DecimalField(max_digits=10, decimal_places=6, default=Decimal('0'))
    uprate = models.DecimalField(max_digits=10, decimal_places=6, default=Decimal('0'))
    cubic_conversion = models.DecimalField(max_digits=10, decimal_places=3, default=Decimal('0'))
    tailgate_enabled = models.BooleanField(default=False)
    warehouse_handling_enabled = models.BooleanField(default=False)
    fixed_handling_charge = models.DecimalField(max_digits=12, decimal_places=4, default=Decimal('0'))
    hand_unload_enabled = models.BooleanField(default=False)
    subzone_enabled = models.BooleanField(default=False)
    area_enabled = models.BooleanField(default=False)
    overlength_enabled = models.BooleanField(default=False)
    pallet_enabled = models.BooleanField(default=True)
    carton_enabled = models.BooleanField(default=True)
    zone_enabled = models.BooleanField(default=True)
    postcode_zones_enabled = models.BooleanField(default=False)
    empty_rate_enabled = models.BooleanField(default=False)
    base_status = models.CharField(max_length=5, default='L')
    order_ready_rule = models.CharField(max_length=40, default='GOOD')
    active = models.BooleanField(default=True)

    class Meta:
        unique_together = [('client', 'carrier_service')]
        ordering = ['client__code', 'carrier_service__carrier__code']

    def __str__(self):
        return f'{self.client.code} {self.carrier_service}'
