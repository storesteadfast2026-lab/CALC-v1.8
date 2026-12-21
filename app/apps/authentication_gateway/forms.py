from django import forms
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.core.exceptions import ValidationError
from django.db.models import Q

from apps.clients.models import Client

from .models import CalculatorUserProfile
from .credentials import UppercaseCredentialsMixin
from .services import (
    ADMINISTRATORS_GROUP,
    CUSTOMERS_GROUP,
    PRIMARY_ACCESS_GROUPS,
    STEADFAST_USERS_GROUP,
    primary_access_group_for,
)


class CalculatorUserProfileAdminForm(forms.ModelForm):
    class Meta:
        model = CalculatorUserProfile
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get('role')
        scope = cleaned.get('client_scope')
        client = cleaned.get('client')
        allowed_clients = cleaned.get('allowed_clients')
        user = cleaned.get('user')

        if role == CalculatorUserProfile.Role.CUSTOMER_USER:
            if scope != CalculatorUserProfile.ClientScope.SINGLE_CLIENT:
                self.add_error('client_scope', 'Customer User must use Single client scope.')
            if not client:
                self.add_error('client', 'Customer User requires one active client.')
            elif not client.active:
                self.add_error('client', 'Customer User client must be active.')
            if allowed_clients:
                self.add_error(
                    'allowed_clients',
                    'Customer User cannot have selected internal clients.',
                )
            if user and user.is_staff:
                self.add_error('user', 'Customer User cannot have Django Admin access.')

        if role == CalculatorUserProfile.Role.INTERNAL_USER:
            if client:
                self.add_error('client', 'Internal User must not use the single client field.')
            if scope == CalculatorUserProfile.ClientScope.SELECTED_CLIENTS:
                if not allowed_clients:
                    self.add_error(
                        'allowed_clients',
                        'Selected clients scope requires at least one active client.',
                    )
                elif allowed_clients.filter(active=False).exists():
                    self.add_error('allowed_clients', 'All selected clients must be active.')
            elif scope == CalculatorUserProfile.ClientScope.ALL_CLIENTS:
                if allowed_clients:
                    self.add_error(
                        'allowed_clients',
                        'All clients scope must not include a selected-client list.',
                    )
            else:
                self.add_error(
                    'client_scope',
                    'Internal User must use All clients or Selected clients scope.',
                )

            if user and user.is_staff and not user.is_superuser:
                if scope != CalculatorUserProfile.ClientScope.ALL_CLIENTS:
                    self.add_error(
                        'client_scope',
                        'A normal Django Administrator must be Internal User / All clients.',
                    )

        if user and not user.is_active and cleaned.get('calculator_access'):
            raise ValidationError(
                'Inactive Django users cannot have effective calculator access. '
                'Disable calculator access or reactivate the user.'
            )

        return cleaned


PRIMARY_ACCESS_GROUP_CHOICES = (
    (ADMINISTRATORS_GROUP, 'Administrators — Calculator and operational Django Admin'),
    (CUSTOMERS_GROUP, 'Customers — Calculator for one client'),
    (STEADFAST_USERS_GROUP, 'Steadfast Users — Internal calculator access'),
)


def _primary_access_group_field():
    return forms.ChoiceField(
        label='Primary access group',
        choices=PRIMARY_ACCESS_GROUP_CHOICES,
        required=True,
        help_text=(
            'Permissions are inherited from this group. Individual user '
            'permissions are disabled.'
        ),
    )


def _calculator_client_field():
    return forms.ModelChoiceField(
        label='Customer client',
        queryset=Client.objects.none(),
        required=False,
        help_text='Required only for Customers.',
    )


def _calculator_client_scope_field():
    scope = CalculatorUserProfile.ClientScope
    return forms.ChoiceField(
        label='Client scope',
        choices=(
            (scope.ALL_CLIENTS, scope.ALL_CLIENTS.label),
            (scope.SELECTED_CLIENTS, scope.SELECTED_CLIENTS.label),
        ),
        required=False,
        initial=scope.ALL_CLIENTS,
    )


def _calculator_allowed_clients_field():
    return forms.ModelMultipleChoiceField(
        label='Allowed clients',
        queryset=Client.objects.none(),
        required=False,
        widget=FilteredSelectMultiple('clients', is_stacked=False),
        help_text='Move the clients this user can access to Chosen clients.',
    )


class PrimaryAccessFieldsMixin:
    """Clear group-based access behaviour shared by User add/change forms."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['calculator_client'].queryset = Client.objects.filter(
            Client.CAN_QUOTE
        ).order_by('code')
        allowed_clients_field = self.fields['calculator_allowed_clients']
        eligible_clients = Q(active=True)

        user = self.instance
        if 'is_superuser' in self.fields:
            self.fields['primary_access_group'].required = False
            self.fields['is_superuser'].help_text = (
                'Full administration access, including users and group permissions. '
                'Only a Super User can grant this access.'
            )
        if user and user.pk:
            if user.is_superuser:
                self.fields['primary_access_group'].required = False
                if 'is_superuser' not in self.fields:
                    self.fields['primary_access_group'].disabled = True
                    self.fields['calculator_client'].disabled = True
                    self.fields['calculator_client_scope'].disabled = True
                    allowed_clients_field.disabled = True
                self.fields['primary_access_group'].help_text = (
                    'Super User access comes from Django is_superuser and does '
                    'not require a primary access group. Select a group when '
                    'removing Super User access.'
                )
            else:
                try:
                    self.initial['primary_access_group'] = primary_access_group_for(user)
                except ValidationError:
                    # Preserve a visible validation error in clean() without
                    # guessing which conflicting group should win.
                    self.initial['primary_access_group'] = ''

            try:
                profile = user.calculator_profile
            except CalculatorUserProfile.DoesNotExist:
                profile = None
            if profile and profile.role == CalculatorUserProfile.Role.CUSTOMER_USER:
                self.initial['calculator_client'] = profile.client_id
            if profile and profile.client_scope == CalculatorUserProfile.ClientScope.SELECTED_CLIENTS:
                self.initial['calculator_client_scope'] = profile.client_scope
                assigned_clients = profile.allowed_clients.values_list('pk', flat=True)
                self.initial['calculator_allowed_clients'] = assigned_clients
                eligible_clients |= Q(pk__in=assigned_clients)

        allowed_clients_field.queryset = Client.objects.filter(eligible_clients).order_by('code')

    def clean(self):
        cleaned = super().clean()
        user = self.instance
        if cleaned.get('is_superuser', bool(user and user.is_superuser)):
            return cleaned

        group_name = cleaned.get('primary_access_group')
        client = cleaned.get('calculator_client')
        if group_name not in PRIMARY_ACCESS_GROUPS:
            self.add_error('primary_access_group', 'Select one primary access group.')
        elif group_name == CUSTOMERS_GROUP:
            if client is None:
                self.add_error(
                    'calculator_client',
                    'Select one client for this customer user.',
                )
        elif client is not None:
            self.add_error(
                'calculator_client',
                'Only Customers use the single Customer client field.',
            )
        if (
            group_name == STEADFAST_USERS_GROUP
            and cleaned.get('calculator_client_scope') == CalculatorUserProfile.ClientScope.SELECTED_CLIENTS
            and 'calculator_allowed_clients' in cleaned
            and not any(client.active for client in cleaned['calculator_allowed_clients'])
        ):
            self.add_error('calculator_allowed_clients', 'Choose at least one active client.')
        return cleaned


class STHUserCreationForm(UppercaseCredentialsMixin, PrimaryAccessFieldsMixin, UserCreationForm):
    primary_access_group = _primary_access_group_field()
    calculator_client = _calculator_client_field()
    calculator_client_scope = _calculator_client_scope_field()
    calculator_allowed_clients = _calculator_allowed_clients_field()

    def validate_password_for_user(self, user):
        # The selected group is only saved after the new user has a primary key.
        user._password_policy_group = self.cleaned_data.get('primary_access_group')
        try:
            super().validate_password_for_user(user)
        finally:
            del user._password_policy_group

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ('username', 'email', 'first_name', 'last_name', 'is_active')


class STHUserChangeForm(UppercaseCredentialsMixin, PrimaryAccessFieldsMixin, UserChangeForm):
    primary_access_group = _primary_access_group_field()
    calculator_client = _calculator_client_field()
    calculator_client_scope = _calculator_client_scope_field()
    calculator_allowed_clients = _calculator_allowed_clients_field()

    class Meta(UserChangeForm.Meta):
        model = get_user_model()
        fields = ('username', 'email', 'first_name', 'last_name', 'is_active')

