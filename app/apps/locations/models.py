from django.db import models
from django.db.models import Exists, OuterRef, Q
from apps.clients.models import Client


class FromAddressQuerySet(models.QuerySet):
    def for_customer(self, customer):
        assignment = FromAddressCustomer.objects.filter(address_id=OuterRef('pk'), customer=customer)
        return self.filter(Q(available_to_all=True) | Exists(assignment))


class FromAddress(models.Model):
    """Origin address configured through Django Admin."""
    # Retain the original workbook account and default flag for existing records.
    client = models.ForeignKey(
        Client, on_delete=models.SET_NULL, related_name='from_addresses', null=True, editable=False,
    )
    name = models.CharField(max_length=120)
    address_line_1 = models.CharField(max_length=180, blank=True)
    address_line_2 = models.CharField(max_length=180, blank=True)
    suburb = models.CharField(max_length=120)
    state = models.CharField(max_length=10)
    postcode = models.CharField(max_length=10)
    country = models.CharField(max_length=80, default='Australia')
    is_default = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    available_to_all = models.BooleanField(default=False, verbose_name='All Calculator Customers')
    default_for_all = models.BooleanField(default=False, verbose_name='Default for all')

    objects = FromAddressQuerySet.as_manager()

    class Meta:
        ordering = ['name', 'pk']
        verbose_name_plural = 'from addresses'
        constraints = [
            models.UniqueConstraint(
                fields=['default_for_all'], condition=Q(default_for_all=True),
                name='locations_one_global_origin_default',
            ),
            models.CheckConstraint(
                condition=Q(default_for_all=False) | Q(available_to_all=True),
                name='locations_global_origin_default_requires_access',
            ),
        ]

    def __str__(self):
        return f'{self.name} - {self.suburb} {self.state} {self.postcode}'


class FromAddressCustomer(models.Model):
    address = models.ForeignKey(FromAddress, on_delete=models.CASCADE, related_name='assignments')
    customer = models.ForeignKey(Client, on_delete=models.CASCADE, related_name='origin_assignments')
    is_default = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['address', 'customer'], name='locations_unique_origin_customer'),
            models.UniqueConstraint(
                fields=['customer'], condition=Q(is_default=True), name='locations_one_origin_default_per_customer',
            ),
        ]


class Suburb(models.Model):
    """Australian suburb lookup equivalent to the SUBURBS worksheet."""
    suburb_name = models.CharField(max_length=120)
    state = models.CharField(max_length=10)
    postcode = models.CharField(max_length=10)
    normalized_key = models.CharField(max_length=180, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=['suburb_name', 'state']),
            models.Index(fields=['state', 'postcode']),
        ]
        unique_together = [('suburb_name', 'state', 'postcode')]
        ordering = ['state', 'suburb_name', 'postcode']

    def save(self, *args, **kwargs):
        self.normalized_key = f'{self.state}{self.suburb_name}'.upper().strip()
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.suburb_name}, {self.state} {self.postcode}'
