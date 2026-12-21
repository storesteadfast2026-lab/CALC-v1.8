from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q


def allowed_cubic_margins(options):
    """Return configured whole-number allowances, always including zero."""
    values = {0}
    for raw_value in options or []:
        try:
            value = int(raw_value)
        except (TypeError, ValueError):
            continue
        if 0 <= value <= 100:
            values.add(value)
    return sorted(values)


class Client(models.Model):
    """Customer account that owns a calculator."""
    CAN_QUOTE = Q(quoting_enabled=True) | Q(quoting_enabled__isnull=True, active=True)
    AVAILABLE_FOR_USER_ASSIGNMENT = Q(active=True) | Q(quoting_enabled__isnull=False)
    DIMENSION_FALLBACK_CHOICES = [
        ('NONE', 'No fallback'),
        ('OUTER', 'Outer dimensions'),
        ('INNER', 'Inner dimensions'),
        ('PIECE', 'Piece dimensions'),
    ]
    DIMENSION_FALLBACK_OVERRIDE_CHOICES = [
        ('DEFAULT', 'Use general default'),
        *DIMENSION_FALLBACK_CHOICES,
    ]

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=150)
    dimension_fallback_source = models.CharField(
        max_length=10,
        choices=DIMENSION_FALLBACK_OVERRIDE_CHOICES,
        default='DEFAULT',
        help_text=(
            'Used only when all three primary Product dimensions are zero or missing. '
            'Primary dimensions always take precedence.'
        ),
    )
    # Retain historical account values. Validation uses CarrierGeneralSettings.
    cubic_dimension_confirmation_factor = models.DecimalField(
        max_digits=8,
        decimal_places=3,
        default=Decimal('10'),
        validators=[MinValueValidator(Decimal('1.001'))],
        help_text=(
            'Require Contact Center or Customer Service confirmation when the recorded '
            'cubic volume differs from length × width × height by this factor or more.'
        ),
    )
    active = models.BooleanField(default=True)
    quoting_enabled = models.BooleanField(null=True, default=None, editable=False)
    residential_fee_by_default = models.BooleanField(
        'Residential fee by default',
        default=False,
        help_text='Preselect the residential fee on new quotes for this customer.',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['code']
        verbose_name = 'Freight Account'
        verbose_name_plural = 'Freight Accounts'

    def __str__(self):
        return f'{self.code} - {self.name}'

    @property
    def can_quote(self):
        return self.active if self.quoting_enabled is None else self.quoting_enabled

    @property
    def available_for_user_assignment(self):
        return self.active or self.quoting_enabled is not None


class FreightCalculator(models.Model):
    """Calculator configuration for each client."""
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='calculators')
    name = models.CharField(max_length=150)
    version = models.CharField(max_length=80, blank=True)
    calculation_engine_key = models.CharField(max_length=80, default='sth_v2026_r2')
    custom_freight_enabled = models.BooleanField(default=True)
    cubic_margin_enabled = models.BooleanField(default=True)
    cubic_margin_options = models.JSONField(default=list, blank=True)
    visible_history_days = models.PositiveSmallIntegerField(default=14)
    active = models.BooleanField(default=True)
    archived_at = models.DateTimeField(null=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['client'], condition=models.Q(archived_at__isnull=True),
                name='clients_one_current_freight_calculator',
            ),
        ]

    def __str__(self):
        return f'{self.client.code} / {self.name} {self.version}'

    def allowed_cubic_margins(self):
        return allowed_cubic_margins(self.cubic_margin_options)


class Customer(models.Model):
    """Translogic customer master; independent of Calculator Customers."""

    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=150)
    group = models.CharField(max_length=40, blank=True)
    group1 = models.CharField(max_length=40, blank=True)
    group2 = models.CharField(max_length=40, blank=True)
    their_code = models.CharField(max_length=40, blank=True)
    wh_pick_code = models.CharField(max_length=40, blank=True)
    acn = models.CharField(max_length=40, blank=True)
    abn = models.CharField(max_length=40, blank=True)
    gst_code = models.CharField(max_length=40, blank=True)
    sett_days = models.PositiveSmallIntegerField(null=True, blank=True)
    paydays_type = models.CharField(max_length=40, blank=True)
    source_date = models.DateField(null=True, blank=True)
    source_user = models.CharField(max_length=80, blank=True)
    is_special = models.BooleanField(default=False)
    source_row_number = models.PositiveIntegerField()
    raw_data = models.JSONField(default=dict)
    linked_client = models.OneToOneField(
        Client, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='translogic_customer', verbose_name='Calculator Customer',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['code']
        verbose_name = 'Customer'
        verbose_name_plural = 'Customers'
        constraints = [
            models.CheckConstraint(
                condition=Q(is_special=False) | Q(linked_client__isnull=True),
                name='clients_special_customer_unlinked',
            ),
        ]

    def clean(self):
        super().clean()
        if self.is_special and self.linked_client_id:
            raise ValidationError({'linked_client': 'The special Customer cannot be linked to a Calculator Customer.'})

    def __str__(self):
        return f'{self.code} — {self.name}'


class CustomerCarrierProfileAssignment(models.Model):
    """Administrative assignment to a profile identified by its account and service."""

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='carrier_profile_assignments')
    profile_account = models.ForeignKey(Client, on_delete=models.CASCADE)
    carrier_service = models.ForeignKey('carriers.CarrierService', on_delete=models.CASCADE)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['customer', 'profile_account', 'carrier_service'],
                name='clients_unique_customer_carrier_profile',
            ),
        ]


class CustomerCalculatorOptions(models.Model):
    """Options that can be set independently of a linked Freight Account."""

    customer = models.OneToOneField(Customer, on_delete=models.CASCADE, related_name='calculator_options')
    use_general_defaults = models.BooleanField(default=True)
    custom_freight_enabled = models.BooleanField(default=False)
    cubic_margin_enabled = models.BooleanField(default=False)
    cubic_margin_options = models.JSONField(default=list, blank=True)
    visible_history_days = models.PositiveSmallIntegerField(default=14)

    def allowed_cubic_margins(self):
        return allowed_cubic_margins(self.cubic_margin_options)


def customer_import_upload_to(instance, filename):
    return f'customer_imports/{instance.pk}/{filename}'


class CustomerImport(models.Model):
    """Durable history of a confirmed Customer import."""

    filename = models.CharField(max_length=255)
    source_file = models.FileField(upload_to=customer_import_upload_to)
    sha256 = models.CharField(max_length=64)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    total_rows = models.PositiveIntegerField()
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    unchanged_count = models.PositiveIntegerField(default=0)
    missing_count = models.PositiveIntegerField(default=0)
    invalid_count = models.PositiveIntegerField(default=0)
    duplicate_count = models.PositiveIntegerField(default=0)
    special_count = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=30, default='IMPORTED')
    details = models.JSONField(default=dict)

    class Meta:
        ordering = ['-uploaded_at']
        verbose_name = 'Customer import'

    def __str__(self):
        return f'{self.filename} — {self.uploaded_at:%Y-%m-%d %H:%M}'


class CommercialCustomer(models.Model):
    """Commercial grouping, independent of Translogix Customer and Calculator Client."""
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=150)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['code']
        verbose_name = 'Commercial Customer'

    def __str__(self):
        return f'{self.code} — {self.name}'


class CustomerSection(models.Model):
    """One source Customer code belongs to at most one commercial Customer."""
    commercial_customer = models.ForeignKey(
        CommercialCustomer, on_delete=models.PROTECT, related_name='sections')
    source_customer = models.OneToOneField(
        Customer, on_delete=models.PROTECT, related_name='commercial_section')
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['source_customer__code']
        verbose_name = 'Customer Section'

    def clean(self):
        super().clean()
        if self.source_customer_id and self.source_customer.is_special:
            raise ValidationError({'source_customer': 'A special source Customer cannot be assigned as a Section.'})

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.source_customer.code} → {self.commercial_customer.code}'
