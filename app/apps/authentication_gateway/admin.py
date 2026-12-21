import json
import logging

from django.contrib import admin
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import EmailMessage
from django.http import HttpResponseNotAllowed, HttpResponseRedirect, JsonResponse
from django.urls import path, reverse
from django.utils.html import format_html

from config.admin_widgets import NumericUnitAdminMixin

from .forms import CalculatorUserProfileAdminForm
from .models import CalculatorUserProfile, InterfaceSettings
from .support_messages import (
    CONTACT_FIELDS, FTP_MESSAGE_FIELDS, FTP_REPORT_DEFAULT_MESSAGE, MESSAGE_DEFAULTS, InterfaceSettingsForm,
)
from django.db.models import Q
from apps.clients.models import Client
from .credentials import UppercaseAdminPasswordChangeForm


logger = logging.getLogger(__name__)


@admin.register(InterfaceSettings)
class InterfaceSettingsAdmin(NumericUnitAdminMixin, admin.ModelAdmin):
    numeric_units = {'autosave_minutes': 'min'}
    form = InterfaceSettingsForm
    fieldsets = (
        (None, {'fields': ('enter_moves_to_next_field', 'autosave_enabled', 'autosave_minutes')}),
        ('Customer Service', {
            'fields': (*CONTACT_FIELDS, *MESSAGE_DEFAULTS, 'support_message_preview'),
            'description': (
                'Use {contact} to insert the contact details. '
                'Leave a message blank to use the default wording.'
            ),
        }),
        ('FTP Messages', {'fields': (FTP_MESSAGE_FIELDS[0], (FTP_MESSAGE_FIELDS[1], 'ftp_test_button'))}),
    )
    readonly_fields = ('support_message_preview', 'ftp_test_button')

    class Media:
        js = ('admin/interface_support_preview.js',)

    @admin.display(description='Message preview')
    def support_message_preview(self, obj):
        return format_html(
            '<div data-support-message-preview="{}"></div>',
            json.dumps(MESSAGE_DEFAULTS),
        )

    @admin.display(description='Test email')
    def ftp_test_button(self, obj):
        return format_html(
            '<button type="button" class="button" data-ftp-test-url="{}">Send test email</button>'
            '<div data-ftp-test-status role="status"></div>',
            reverse('admin:authentication_gateway_interfacesettings_ftp_test', current_app=self.admin_site.name),
        )

    def get_urls(self):
        return [
            path('ftp-test/', self.admin_site.admin_view(self.send_ftp_test),
                 name='authentication_gateway_interfacesettings_ftp_test'),
            *super().get_urls(),
        ]

    def send_ftp_test(self, request):
        if not self.has_change_permission(request):
            raise PermissionDenied
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        fields = self.form.base_fields
        try:
            recipient = fields['ftp_report_recipient'].clean(request.POST.get('ftp_report_recipient'))
        except ValidationError:
            recipient = ''
        if not recipient:
            return JsonResponse({'message': 'Enter a valid email recipient.'}, status=400)
        try:
            message = fields['ftp_report_message'].clean(request.POST.get('ftp_report_message'))
        except ValidationError:
            return JsonResponse({'message': 'The email message must be 2,000 characters or fewer.'}, status=400)

        email = EmailMessage(
            '[Test] FTP import results',
            '\n\n'.join([
                message or FTP_REPORT_DEFAULT_MESSAGE,
                'Sample results',
                'products.xls — OK (with items to review)\n'
                'Products imported: 2\nProducts not imported: 1\n'
                '- SAMPLE-SKU: Missing product dimensions.',
                'fuel.xls — Failed\nNo records were applied.\n- Required column missing.',
            ]),
            to=[recipient],
        )
        try:
            sent = email.send()
        except OSError:
            logger.exception('Could not send FTP test email')
            sent = 0
        if not sent:
            return JsonResponse({'message': 'Could not send the test email.'}, status=502)
        return JsonResponse({'message': 'Test email sent.'})

    def changelist_view(self, request, extra_context=None):
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        return HttpResponseRedirect(reverse(
            'admin:authentication_gateway_interfacesettings_change',
            args=(1,), current_app=self.admin_site.name,
        ))

    def has_module_permission(self, request):
        return is_django_administrator(request.user)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return is_django_administrator(request.user)

    def has_change_permission(self, request, obj=None):
        return is_django_administrator(request.user)


class CustomerCodeFilter(admin.SimpleListFilter):
    title = 'Customer code'
    parameter_name = 'customer_code'

    def lookups(self, request, model_admin):
        return [(code, code) for code in Client.objects.order_by('code').values_list('code', flat=True)]

    def queryset(self, request, queryset):
        if not self.value():
            return queryset
        return queryset.filter(
            Q(calculator_profile__client__code=self.value()) |
            Q(calculator_profile__allowed_clients__code=self.value())
        ).distinct()


@admin.register(CalculatorUserProfile)
class CalculatorUserProfileAdmin(admin.ModelAdmin):
    form = CalculatorUserProfileAdminForm
    list_display = (
        'user', 'role', 'client_scope', 'client', 'calculator_access', 'updated_at',
    )
    list_filter = ('role', 'client_scope', 'calculator_access')
    search_fields = ('user__username', 'user__email', 'client__code', 'client__name')
    filter_horizontal = ('allowed_clients',)
    list_select_related = ('user', 'client')
    readonly_fields = ('created_at', 'updated_at')

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser


# USER_ADMIN_INTEGRATION_0727.0802
from django.contrib.auth import get_user_model as _get_user_model
from django.contrib.auth.admin import UserAdmin as _DjangoUserAdmin
from django.contrib.auth.admin import GroupAdmin as _DjangoGroupAdmin
from django.contrib.auth.models import Group
from django.contrib.admin.sites import NotRegistered as _NotRegistered

from .forms import STHUserChangeForm, STHUserCreationForm
from .services import (
    ADMINISTRATORS_GROUP,
    configure_user_from_primary_group,
    is_django_administrator,
    primary_access_group_for,
)


class CalculatorProfileStatusFilter(admin.SimpleListFilter):
    title = 'calculator status'
    parameter_name = 'calculator_status'

    def lookups(self, request, model_admin):
        return (
            ('enabled', 'Enabled'),
            ('disabled', 'Disabled'),
            ('missing', 'Not configured'),
        )

    def queryset(self, request, queryset):
        value = self.value()
        if value == 'enabled':
            return queryset.filter(calculator_profile__calculator_access=True)
        if value == 'disabled':
            return queryset.filter(calculator_profile__calculator_access=False)
        if value == 'missing':
            return queryset.filter(calculator_profile__isnull=True)
        return queryset


class CalculatorRoleFilter(admin.SimpleListFilter):
    title = 'calculator role'
    parameter_name = 'calculator_role'

    def lookups(self, request, model_admin):
        return CalculatorUserProfile.Role.choices

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(calculator_profile__role=self.value())
        return queryset


class CalculatorScopeFilter(admin.SimpleListFilter):
    title = 'client scope'
    parameter_name = 'calculator_scope'

    def lookups(self, request, model_admin):
        return CalculatorUserProfile.ClientScope.choices

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(calculator_profile__client_scope=self.value())
        return queryset


try:
    admin.site.unregister(CalculatorUserProfile)
except _NotRegistered:
    pass


@admin.register(CalculatorUserProfile)
class HiddenCalculatorUserProfileAdmin(CalculatorUserProfileAdmin):
    """Direct diagnostic view, hidden from the normal Admin menu."""

    def has_module_permission(self, request):
        return False


_User = _get_user_model()
try:
    admin.site.unregister(_User)
except _NotRegistered:
    pass


class AccountDialogAdminMixin:
    def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
        is_account_dialog = request.GET.get('_account_dialog') == '1' and request.GET.get('_popup') == '1'
        if is_account_dialog:
            extra_context = {**(extra_context or {}), 'is_account_dialog': True}
        response = super().changeform_view(request, object_id, form_url, extra_context)
        if is_account_dialog:
            response['X-Frame-Options'] = 'SAMEORIGIN'
            if 'popup_response_data' in (getattr(response, 'context_data', None) or {}):
                response.template_name = 'admin/account_dialog_saved.html'
        return response


@admin.register(_User)
class STHUserAdmin(AccountDialogAdminMixin, _DjangoUserAdmin):
    class Media:
        js = ('js/user_client_scope.js',)

    """Group-based account and calculator-access administration."""

    change_password_form = UppercaseAdminPasswordChangeForm
    change_list_template = 'admin/users_groups_change_list.html'
    form = STHUserChangeForm
    add_form = STHUserCreationForm
    inlines = ()

    def get_urls(self):
        return [
            path(
                '<int:object_id>/active/',
                self.admin_site.admin_view(self.set_active),
                name='auth_user_set_active',
            ),
            *super().get_urls(),
        ]

    def set_active(self, request, object_id):
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        user = self.get_object(request, str(object_id))
        if user is None or not self.has_change_permission(request, user):
            raise PermissionDenied
        value = request.POST.get('active')
        if value not in ('0', '1'):
            return JsonResponse({'error': 'Invalid account status.'}, status=400)
        active = value == '1'
        if user.pk == request.user.pk and not active:
            return JsonResponse({'error': 'You cannot deactivate your own account here.'}, status=400)
        if user.is_active != active:
            user.is_active = active
            user.save(update_fields=['is_active'])
            self.log_change(request, user, 'Activated account.' if active else 'Deactivated account.')
        return JsonResponse({'active': user.is_active})

    @admin.display(description='Active', ordering='is_active')
    def active_toggle(self, user):
        return format_html(
            '<input type="checkbox" aria-label="Active: {}" data-account-active="{}"'
            ' data-user-id="{}" disabled{}>',
            user.username,
            reverse('admin:auth_user_set_active', args=[user.pk], current_app=self.admin_site.name),
            user.pk,
            ' checked' if user.is_active else '',
        )

    def changelist_view(self, request, extra_context=None):
        group_admin = self.admin_site.get_model_admin(Group)
        context = dict(extra_context or {})
        if group_admin.has_view_or_change_permission(request):
            context.update(
                show_groups=True,
                groups=group_admin.get_queryset(request).order_by('name'),
                can_add_group=group_admin.has_add_permission(request),
            )
        return super().changelist_view(request, extra_context=context)

    fieldsets = (
        (
            'Account',
            {
                'fields': ('username', 'password', 'is_active'),
            },
        ),
        (
            'Personal information',
            {
                'fields': ('first_name', 'last_name', 'email'),
            },
        ),
        (
            'Group-based access',
            {
                'fields': (
                    'primary_access_group',
                    'calculator_client',
                    'calculator_client_scope',
                    'calculator_allowed_clients',
                    'effective_access_summary',
                ),
                'description': (
                    'Assign one primary group. Django permissions are managed '
                    'only in Groups; individual user permissions are not available.'
                ),
            },
        ),
        (
            'Important dates',
            {
                'classes': ('collapse',),
                'fields': ('last_login', 'date_joined'),
            },
        ),
    )
    add_fieldsets = (
        (
            'Account',
            {
                'classes': ('wide',),
                'fields': (
                    'username',
                    'email',
                    'first_name',
                    'last_name',
                    'is_active',
                    'primary_access_group',
                    'calculator_client',
                    'calculator_client_scope',
                    'calculator_allowed_clients',
                    'password1',
                    'password2',
                ),
            },
        ),
    )
    readonly_fields = ('last_login', 'date_joined', 'effective_access_summary')
    list_display = (
        'username',
        'email',
        'active_toggle',
        'primary_group',
        'calculator_status',
        'calculator_role',
        'calculator_scope',
        'calculator_clients',
        'admin_level',
        'last_login',
        'date_joined',
    )
    list_display_links = ('username', 'email')
    list_filter = (
        CustomerCodeFilter,
        'date_joined',
        CalculatorProfileStatusFilter,
        CalculatorRoleFilter,
        CalculatorScopeFilter,
        'is_active',
        'is_staff',
        'is_superuser',
    )
    search_fields = (
        'username',
        'email',
        'first_name',
        'last_name',
        'calculator_profile__client__code',
        'calculator_profile__client__name',
        'calculator_profile__allowed_clients__code',
        'calculator_profile__allowed_clients__name',
    )
    ordering = ('username',)
    list_per_page = 50

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if request.user.is_superuser:
            return (*fieldsets, ('Super User access', {'fields': ('is_superuser',)}))
        return fieldsets

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if not request.user.is_superuser:
            queryset = queryset.filter(is_superuser=False)
        return (
            queryset
            .select_related('calculator_profile', 'calculator_profile__client')
            .prefetch_related('calculator_profile__allowed_clients', 'groups')
            .distinct()
        )

    @staticmethod
    def _profile(obj):
        try:
            return obj.calculator_profile
        except CalculatorUserProfile.DoesNotExist:
            return None

    @admin.display(
        description='Calculator status',
        ordering='calculator_profile__calculator_access',
    )
    def calculator_status(self, obj):
        profile = self._profile(obj)
        if profile is None:
            return 'Not configured'
        return 'Enabled' if profile.calculator_access else 'Disabled'

    @admin.display(description='Calculator role', ordering='calculator_profile__role')
    def calculator_role(self, obj):
        profile = self._profile(obj)
        return profile.get_role_display() if profile else '\u2014'

    @admin.display(
        description='Client scope',
        ordering='calculator_profile__client_scope',
    )
    def calculator_scope(self, obj):
        profile = self._profile(obj)
        return profile.get_client_scope_display() if profile else '\u2014'

    @admin.display(description='Client access')
    def calculator_clients(self, obj):
        profile = self._profile(obj)
        if profile is None:
            return '\u2014'
        if profile.role == CalculatorUserProfile.Role.CUSTOMER_USER:
            return profile.client.code if profile.client_id else 'Missing client'
        if profile.client_scope == CalculatorUserProfile.ClientScope.ALL_CLIENTS:
            return 'All active clients'
        clients = list(profile.allowed_clients.all())
        return ', '.join(client.code for client in clients) or 'No clients selected'

    @admin.display(description='Primary group')
    def primary_group(self, obj):
        if obj.is_superuser:
            return 'Super User'
        try:
            return primary_access_group_for(obj) or 'Not assigned'
        except Exception:
            return 'Conflicting groups'

    @admin.display(description='Django Admin access', ordering='is_superuser')
    def admin_level(self, obj):
        if obj.is_superuser:
            return 'Super User'
        if (
            obj.is_staff
            and any(
                group.name == ADMINISTRATORS_GROUP
                for group in obj.groups.all()
            )
        ):
            return 'Administrator'
        if obj.is_staff:
            return 'Staff without approved group'
        return 'No Admin access'

    @admin.display(description='Effective access')
    def effective_access_summary(self, obj):
        if not obj or not obj.pk:
            return 'Effective access is calculated after the user is saved.'
        if obj.is_superuser:
            return format_html(
                '<strong>Super User</strong><br>'
                'Django Admin: full access<br>'
                'Calculator access: optional profile<br>'
                'Permissions source: Django is_superuser'
            )

        group_name = self.primary_group(obj)
        profile = self._profile(obj)
        calculator_access = (
            'Enabled' if profile and profile.calculator_access else 'Not configured'
        )
        client_access = self.calculator_clients(obj)
        admin_access = (
            'Operational Django Admin'
            if group_name == ADMINISTRATORS_GROUP
            else 'No Django Admin access'
        )
        return format_html(
            '<strong>{}</strong><br>'
            'Calculator access: {}<br>'
            'Client access: {}<br>'
            'Django Admin: {}<br>'
            'Individual permissions: disabled',
            group_name,
            calculator_access,
            client_access,
            admin_access,
        )

    def save_model(self, request, obj, form, change):
        if obj.is_superuser:
            obj.is_staff = True
        super().save_model(request, obj, form, change)
        if obj.is_superuser:
            return
        configure_user_from_primary_group(
            obj,
            form.cleaned_data['primary_access_group'],
            form.cleaned_data.get('calculator_client'),
            client_scope=form.cleaned_data.get('calculator_client_scope'),
            allowed_clients=form.cleaned_data.get('calculator_allowed_clients'),
        )

    def has_module_permission(self, request):
        return is_django_administrator(request.user)

    def has_view_permission(self, request, obj=None):
        return is_django_administrator(request.user) and (
            obj is None or not obj.is_superuser or request.user.is_superuser
        )

    def has_add_permission(self, request):
        return is_django_administrator(request.user)

    def has_change_permission(self, request, obj=None):
        return self.has_view_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_superuser


admin.site.unregister(Group)


@admin.register(Group)
class ProtectedGroupAdmin(AccountDialogAdminMixin, _DjangoGroupAdmin):
    """Group permissions can only be managed by an active Super User."""

    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request)

