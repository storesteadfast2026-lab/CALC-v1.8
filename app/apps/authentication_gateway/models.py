from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.core.validators import MinValueValidator, MaxValueValidator


class InterfaceSettings(models.Model):
    """One shared configuration for the administration interface."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    enter_moves_to_next_field = models.BooleanField(
        default=True,
        help_text='Enter moves to the next editable text field in Administration without saving. Reload open pages after changing this option.',
    )
    autosave_enabled = models.BooleanField(default=True)
    autosave_minutes = models.PositiveSmallIntegerField(
        default=5, validators=[MinValueValidator(1), MaxValueValidator(120)],
        help_text='Minutes between automatic saves of existing records (1–120).',
    )

    customer_service_messages = models.JSONField(default=dict, blank=True, editable=False)

    class Meta:
        verbose_name = 'Interface settings'
        verbose_name_plural = 'Interface settings'
        constraints = [models.CheckConstraint(condition=Q(id=1), name='one_interface_settings')]

    def __str__(self):
        return 'Interface settings'


class LoginSecurityPolicy(models.Model):
    class IPMode(models.TextChoices):
        BLOCKLIST = 'blocklist', 'Allow all except blocked IPs'
        ALLOWLIST = 'allowlist', 'Allow only IPs on the allowlist'

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    two_factor_enabled = models.BooleanField(default=False)
    authenticator_groups = models.JSONField(null=True, blank=True)
    ip_mode = models.CharField(max_length=12, choices=IPMode.choices, default=IPMode.BLOCKLIST)
    allowlist = models.TextField(blank=True)
    blocklist = models.TextField(blank=True)
    password_requirements = models.JSONField(default=dict, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(id=1), name='one_login_security_policy')]

    @classmethod
    def current(cls):
        return cls.objects.filter(pk=1).first() or cls()


class LoginAuthenticator(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    nonce = models.UUIDField(editable=False)
    key_fingerprint = models.CharField(max_length=64, editable=False)
    last_step = models.BigIntegerField(default=-1)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    blocked_until = models.DateTimeField(null=True)


class CalculatorUserProfile(models.Model):
    """Calculator role and client scope attached to Django's built-in user."""

    class Role(models.TextChoices):
        CUSTOMER_USER = 'CUSTOMER_USER', 'Customer User'
        INTERNAL_USER = 'INTERNAL_USER', 'Internal User'

    class ClientScope(models.TextChoices):
        SINGLE_CLIENT = 'SINGLE_CLIENT', 'Single client'
        ALL_CLIENTS = 'ALL_CLIENTS', 'All clients'
        SELECTED_CLIENTS = 'SELECTED_CLIENTS', 'Selected clients'

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='calculator_profile',
    )
    role = models.CharField(max_length=30, choices=Role.choices)
    client_scope = models.CharField(max_length=30, choices=ClientScope.choices)
    client = models.ForeignKey(
        'clients.Client',
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='customer_users',
        help_text='Required only for Customer User.',
    )
    allowed_clients = models.ManyToManyField(
        'clients.Client',
        blank=True,
        related_name='authorized_internal_users',
        help_text='Used only for Internal User with Selected clients scope.',
    )
    calculator_access = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['user__username']
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        role='CUSTOMER_USER',
                        client_scope='SINGLE_CLIENT',
                        client__isnull=False,
                    )
                    | Q(
                        role='INTERNAL_USER',
                        client_scope__in=['ALL_CLIENTS', 'SELECTED_CLIENTS'],
                        client__isnull=True,
                    )
                ),
                name='authgw_profile_role_scope_client_valid',
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}

        if self.role == self.Role.CUSTOMER_USER:
            if self.client_scope != self.ClientScope.SINGLE_CLIENT:
                errors['client_scope'] = 'Customer User must use Single client scope.'
            if self.client_id is None:
                errors['client'] = 'Customer User requires one client.'
            elif not self.client.available_for_user_assignment:
                errors['client'] = 'This client is unavailable for user assignment.'
            if self.user_id and self.user.is_staff:
                errors['user'] = 'Customer User cannot have Django Admin access.'

        elif self.role == self.Role.INTERNAL_USER:
            if self.client_scope not in {
                self.ClientScope.ALL_CLIENTS,
                self.ClientScope.SELECTED_CLIENTS,
            }:
                errors['client_scope'] = (
                    'Internal User must use All clients or Selected clients scope.'
                )
            if self.client_id is not None:
                errors['client'] = 'Internal User must not use the single client field.'

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f'{self.user.get_username()} / {self.get_role_display()}'
