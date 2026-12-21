from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.authentication_gateway.admin import STHUserAdmin
from apps.authentication_gateway.forms import (
    STHUserChangeForm,
    STHUserCreationForm,
)
from apps.authentication_gateway.models import CalculatorUserProfile, LoginSecurityPolicy
from apps.authentication_gateway.services import (
    ADMINISTRATORS_GROUP,
    CUSTOMERS_GROUP,
    STEADFAST_USERS_GROUP,
    configure_user_from_primary_group,
    primary_access_group_for,
)
from apps.clients.models import Client


class GroupBasedUserAdminTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.superuser = self.User.objects.create_superuser(
            username='super',
            email='super@example.com',
            password='test-password',
        )
        self.client.force_login(self.superuser)
        self.client_record = Client.objects.create(code='STH', name='STH')
        for group_name in (
            ADMINISTRATORS_GROUP,
            CUSTOMERS_GROUP,
            STEADFAST_USERS_GROUP,
        ):
            Group.objects.create(name=group_name)

    def test_builtin_user_admin_is_replaced_without_profile_inline(self):
        model_admin = admin.site._registry[self.User]
        self.assertIsInstance(model_admin, STHUserAdmin)
        self.assertEqual(model_admin.inlines, ())
        self.assertIs(model_admin.form, STHUserChangeForm)
        self.assertIs(model_admin.add_form, STHUserCreationForm)

    def test_user_change_page_uses_primary_group_and_hides_individual_permissions(self):
        user = self.User.objects.create_user(
            username='customer@example.com',
            password='test-password',
        )
        configure_user_from_primary_group(
            user,
            CUSTOMERS_GROUP,
            self.client_record,
        )

        response = self.client.get(
            reverse('admin:auth_user_change', args=[user.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Primary access group')
        self.assertContains(response, 'Customer client')
        self.assertContains(response, 'Individual permissions: disabled')
        self.assertNotContains(response, 'User permissions')
        self.assertNotContains(response, 'id_user_permissions')

    def test_user_add_page_uses_group_based_fields(self):
        response = self.client.get(reverse('admin:auth_user_add'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Primary access group')
        self.assertContains(response, 'Customer client')
        self.assertNotContains(response, 'User permissions')
        self.assertNotContains(response, 'Staff status')
        self.assertContains(response, 'id_is_superuser')

    def test_customer_client_dropdown_lists_only_clients_with_calculator_access(self):
        Client.objects.create(code='DISABLED', name='Disabled', active=True, quoting_enabled=False)
        Client.objects.create(code='ENABLED', name='Enabled', active=False, quoting_enabled=True)
        Client.objects.create(code='INACTIVE', name='Inactive', active=False)
        user = self.User.objects.create_user(username='calculator-customer')
        configure_user_from_primary_group(user, CUSTOMERS_GROUP, self.client_record)

        urls = (
            reverse('admin:auth_user_add'),
            reverse('admin:auth_user_change', args=[user.pk]),
        )
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url, {'_popup': '1', '_account_dialog': '1'})
                self.assertEqual(response.status_code, 200)
                field = response.context['adminform'].form.fields['calculator_client']
                self.assertEqual(list(field.queryset.values_list('code', flat=True)), ['ENABLED', 'STH'])

    def test_customer_group_creates_single_client_profile(self):
        user = self.User.objects.create_user(username='customer@example.com')

        profile = configure_user_from_primary_group(
            user,
            CUSTOMERS_GROUP,
            self.client_record,
        )

        user.refresh_from_db()
        self.assertEqual(primary_access_group_for(user), CUSTOMERS_GROUP)
        self.assertFalse(user.is_staff)
        self.assertEqual(
            profile.role,
            CalculatorUserProfile.Role.CUSTOMER_USER,
        )
        self.assertEqual(
            profile.client_scope,
            CalculatorUserProfile.ClientScope.SINGLE_CLIENT,
        )
        self.assertEqual(profile.client, self.client_record)

    def test_administrators_group_enables_staff_and_all_clients(self):
        user = self.User.objects.create_user(username='admin@example.com')

        profile = configure_user_from_primary_group(
            user,
            ADMINISTRATORS_GROUP,
        )

        user.refresh_from_db()
        self.assertTrue(user.is_staff)
        self.assertEqual(primary_access_group_for(user), ADMINISTRATORS_GROUP)
        self.assertEqual(
            profile.role,
            CalculatorUserProfile.Role.INTERNAL_USER,
        )
        self.assertEqual(
            profile.client_scope,
            CalculatorUserProfile.ClientScope.ALL_CLIENTS,
        )

    def test_steadfast_group_has_calculator_but_not_admin(self):
        user = self.User.objects.create_user(username='staff@example.com')

        profile = configure_user_from_primary_group(
            user,
            STEADFAST_USERS_GROUP,
        )

        user.refresh_from_db()
        self.assertFalse(user.is_staff)
        self.assertTrue(profile.calculator_access)
        self.assertEqual(
            profile.role,
            CalculatorUserProfile.Role.INTERNAL_USER,
        )
        self.assertEqual(
            profile.client_scope,
            CalculatorUserProfile.ClientScope.ALL_CLIENTS,
        )

    def test_changing_primary_group_removes_previous_primary_group(self):
        user = self.User.objects.create_user(username='changing@example.com')
        configure_user_from_primary_group(
            user,
            CUSTOMERS_GROUP,
            self.client_record,
        )

        configure_user_from_primary_group(user, STEADFAST_USERS_GROUP)

        user.refresh_from_db()
        self.assertEqual(primary_access_group_for(user), STEADFAST_USERS_GROUP)
        self.assertFalse(user.groups.filter(name=CUSTOMERS_GROUP).exists())
        self.assertFalse(user.is_staff)

    def test_customer_requires_active_client(self):
        user = self.User.objects.create_user(username='invalid@example.com')
        with self.assertRaises(ValidationError):
            configure_user_from_primary_group(user, CUSTOMERS_GROUP)

    def test_super_user_does_not_require_primary_group(self):
        result = configure_user_from_primary_group(
            self.superuser,
            ADMINISTRATORS_GROUP,
        )
        self.assertIsNone(result)
        self.assertFalse(
            self.superuser.groups.filter(
                name__in=(
                    ADMINISTRATORS_GROUP,
                    CUSTOMERS_GROUP,
                    STEADFAST_USERS_GROUP,
                )
            ).exists()
        )

    def test_group_permission_is_effective_without_individual_permission(self):
        permission = Permission.objects.get(
            content_type__app_label='clients',
            codename='view_client',
        )
        group = Group.objects.get(name=ADMINISTRATORS_GROUP)
        group.permissions.add(permission)
        user = self.User.objects.create_user(username='permission@example.com')
        configure_user_from_primary_group(user, ADMINISTRATORS_GROUP)

        self.assertTrue(user.has_perm('clients.view_client'))
        self.assertFalse(user.user_permissions.exists())


class DelegatedUserAdminTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        for name in (ADMINISTRATORS_GROUP, CUSTOMERS_GROUP, STEADFAST_USERS_GROUP):
            Group.objects.create(name=name)
        self.account = Client.objects.create(code='STH', name='STH')
        self.superuser = self.User.objects.create_superuser(
            username='protected-super', password='test-password',
        )
        self.operator = self.User.objects.create_user(username='operator')
        configure_user_from_primary_group(self.operator, ADMINISTRATORS_GROUP)
        self.target = self.User.objects.create_user(username='normal-user')
        configure_user_from_primary_group(self.target, STEADFAST_USERS_GROUP)
        self.client.force_login(self.operator)

    def user_url(self, user, action='change'):
        return reverse(f'admin:auth_user_{action}', args=[user.pk])

    def payload(self, **changes):
        data = {
            'username': self.target.username,
            'email': 'updated@example.com',
            'first_name': 'Updated',
            'last_name': 'User',
            'is_active': 'on',
            'primary_access_group': STEADFAST_USERS_GROUP,
            'calculator_client': '',
            '_save': 'Save',
        }
        data.update(changes)
        return data

    def test_administrator_sees_users_and_only_normal_accounts(self):
        response = self.client.get(reverse('admin:auth_user_changelist'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Users &amp; Groups')
        self.assertNotContains(response, reverse('admin:auth_group_changelist'))
        self.assertNotContains(response, 'id="groups-table"')
        self.assertContains(response, self.target.username)
        self.assertNotContains(response, self.superuser.username)
        response = self.client.get(self.user_url(self.target))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id_is_superuser')
        self.assertNotContains(response, 'id_user_permissions')

    def test_administrator_creates_customer_and_assigns_client(self):
        response = self.client.post(reverse('admin:auth_user_add'), self.payload(
            username='new-customer', primary_access_group=CUSTOMERS_GROUP,
            calculator_client=self.account.pk,
            password1='new-test-password-89', password2='new-test-password-89',
        ))
        user = self.User.objects.get(username='NEW-CUSTOMER')
        self.assertRedirects(response, self.user_url(user))
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_staff)
        self.assertEqual(user.calculator_profile.client, self.account)

    def test_steadfast_client_selection_is_saved_and_shown_when_reopened(self):
        second_client = Client.objects.create(code='OTHER', name='Other client')
        url = self.user_url(self.target)
        scopes = CalculatorUserProfile.ClientScope
        selected = {
            'calculator_client_scope': scopes.SELECTED_CLIENTS,
            'calculator_allowed_clients': [self.account.pk, second_client.pk],
        }
        self.assertEqual(self.client.post(url, self.payload(**selected)).status_code, 302)

        response = self.client.get(url)
        self.assertContains(response, 'Client scope')
        self.assertContains(response, 'user_client_scope.js')
        form = response.context['adminform'].form
        self.assertEqual(form['calculator_client_scope'].value(), scopes.SELECTED_CLIENTS)
        self.assertCountEqual(form['calculator_allowed_clients'].value(), selected['calculator_allowed_clients'])

        self.assertEqual(self.client.post(url, self.payload()).status_code, 302)
        self.target.refresh_from_db()
        profile = self.target.calculator_profile
        self.assertEqual(profile.client_scope, scopes.SELECTED_CLIENTS)
        self.assertCountEqual(profile.allowed_clients.all(), [self.account, second_client])

        response = self.client.post(url, self.payload(calculator_client_scope=scopes.SELECTED_CLIENTS))
        self.assertContains(response, 'Choose at least one active client.')
        profile.refresh_from_db()
        self.assertEqual(profile.client_scope, scopes.SELECTED_CLIENTS)
        self.assertCountEqual(profile.allowed_clients.all(), [self.account, second_client])

        response = self.client.post(url, self.payload(calculator_client_scope=scopes.ALL_CLIENTS))
        self.assertEqual(response.status_code, 302)
        profile.refresh_from_db()
        self.assertEqual(profile.client_scope, scopes.ALL_CLIENTS)
        self.assertFalse(profile.allowed_clients.exists())

    def test_password_policy_applies_to_new_and_reset_passwords_for_the_target_group(self):
        self.target.set_password('old')
        self.target.save(update_fields=['password'])
        requirements = {'min_characters': 12, 'min_digits': 2, 'min_symbols': 1}
        LoginSecurityPolicy.objects.create(password_requirements={
            CUSTOMERS_GROUP: requirements, STEADFAST_USERS_GROUP: requirements,
        })
        add_url = reverse('admin:auth_user_add')
        data = self.payload(username='policy-customer', primary_access_group=CUSTOMERS_GROUP,
                            calculator_client=self.account.pk)
        response = self.client.post(add_url, {**data, 'password1': 'weak', 'password2': 'weak'})
        self.assertContains(response, 'Use at least 12 characters.')
        self.assertContains(response, 'Use at least 2 numbers.')
        self.assertContains(response, 'Use at least 1 symbol.')
        self.assertFalse(self.User.objects.filter(username='POLICY-CUSTOMER').exists())
        password = 'test-customer-23!'
        response = self.client.post(add_url, {**data, 'password1': password, 'password2': password})
        self.assertEqual(response.status_code, 302)

        reset_url = self.user_url(self.target, 'password_change')
        response = self.client.post(reset_url, {'password1': 'weak', 'password2': 'weak'})
        self.assertContains(response, 'Use at least 12 characters.')
        self.target.refresh_from_db()
        self.assertTrue(self.target.check_password('old'))
        response = self.client.post(reset_url, {'password1': password, 'password2': password})
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertTrue(self.target.check_password(password.upper()))

    def test_administrator_assigns_normal_role_and_deactivates_account(self):
        response = self.client.post(self.user_url(self.target), self.payload(
            primary_access_group=ADMINISTRATORS_GROUP,
        ))
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_staff)
        self.assertEqual(primary_access_group_for(self.target), ADMINISTRATORS_GROUP)
        data = self.payload(primary_access_group=ADMINISTRATORS_GROUP)
        data.pop('is_active')
        self.assertEqual(self.client.post(self.user_url(self.target), data).status_code, 302)
        self.target.refresh_from_db()
        self.assertFalse(self.target.is_active)
        self.assertFalse(self.target.calculator_profile.calculator_access)

    def test_administrator_resets_normal_user_password(self):
        response = self.client.post(self.user_url(self.target, 'password_change'), {
            'password1': 'reset-test-password-89',
            'password2': 'reset-test-password-89',
        })
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertTrue(self.target.check_password('RESET-TEST-PASSWORD-89'))

    def test_administrator_cannot_access_or_change_superuser_even_by_direct_url(self):
        original_password = self.superuser.password
        for action in ('change', 'password_change', 'delete'):
            with self.subTest(action=action):
                url = self.user_url(self.superuser, action)
                for response in (self.client.get(url), self.client.post(url, self.payload())):
                    self.assertIn(response.status_code, (302, 403, 404))
                    if response.status_code == 302:
                        self.assertNotEqual(response.url, url)
        self.superuser.refresh_from_db()
        self.assertTrue(self.superuser.is_superuser)
        self.assertTrue(self.superuser.is_active)
        self.assertEqual(self.superuser.username, 'protected-super')
        self.assertEqual(self.superuser.password, original_password)

    def test_administrator_cannot_inject_superuser_or_individual_permissions(self):
        permission = Permission.objects.get(codename='change_group')
        for user in (self.target, self.operator):
            with self.subTest(user=user.username):
                response = self.client.post(self.user_url(user), self.payload(
                    username=user.username, primary_access_group=ADMINISTRATORS_GROUP,
                    is_superuser='on', user_permissions=[permission.pk],
                ))
                self.assertEqual(response.status_code, 302)
                user.refresh_from_db()
                self.assertFalse(user.is_superuser)
                self.assertFalse(user.user_permissions.exists())
        response = self.client.post(reverse('admin:auth_user_add'), self.payload(
            username='injected', is_superuser='on',
            password1='new-test-password-89', password2='new-test-password-89',
        ))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.User.objects.get(username='INJECTED').is_superuser)

    def test_administrator_cannot_delete_accounts_or_edit_group_permissions(self):
        self.operator.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='auth', content_type__model__in=('group', 'user'),
        ))
        self.assertEqual(self.client.post(self.user_url(self.target, 'delete'), {
            'post': 'yes',
        }).status_code, 403)
        self.assertTrue(self.User.objects.filter(pk=self.target.pk).exists())
        group = Group.objects.get(name=ADMINISTRATORS_GROUP)
        for url in (
            reverse('admin:auth_group_changelist'),
            reverse('admin:auth_group_add'),
            reverse('admin:auth_group_change', args=[group.pk]),
            reverse('admin:auth_group_delete', args=[group.pk]),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, {'name': 'changed'}).status_code, 403)
        group.refresh_from_db()
        self.assertEqual(group.name, ADMINISTRATORS_GROUP)

    def test_calculator_only_user_cannot_manage_users(self):
        self.client.force_login(self.target)
        response = self.client.get(reverse('admin:auth_user_changelist'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response.url)

    def test_superuser_creates_another_superuser_without_primary_group(self):
        self.client.force_login(self.superuser)
        response = self.client.post(reverse('admin:auth_user_add'), self.payload(
            username='second-super', is_superuser='on', primary_access_group='',
            password1='new-test-password-89', password2='new-test-password-89',
        ))
        self.assertEqual(response.status_code, 302)
        user = self.User.objects.get(username='SECOND-SUPER')
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.is_staff)
        self.assertEqual(self.client.get(reverse('admin:auth_group_changelist')).status_code, 200)

    def test_superuser_sees_groups_above_users_from_one_menu_entry(self):
        self.client.force_login(self.superuser)
        users_url = reverse('admin:auth_user_changelist')
        response = self.client.get(users_url)
        group = Group.objects.get(name=ADMINISTRATORS_GROUP)
        group_url = reverse('admin:auth_group_change', args=(group.pk,))
        self.assertContains(response, f'<a href="{group_url}">{group.name}</a>', html=True)
        self.assertContains(response, reverse('admin:auth_group_add'))
        markup = response.content.decode()
        self.assertLess(markup.index('id="groups-table"'), markup.index('id="result_list"'))
        entries = response.context['sidebar_settings_models']
        self.assertEqual([(row['name'], row['admin_url']) for row in entries
                          if row['object_name'] in ('User', 'Group')], [('Users & Groups', users_url)])
        self.assertEqual(response.context['current_menu_url'], users_url)

    def test_account_dialog_preserves_django_validation_and_confirms_saved_form(self):
        self.client.force_login(self.superuser)
        params = '?_popup=1&_account_dialog=1'
        user_url = self.user_url(self.target)
        group = Group.objects.create(name='Dispatch')
        group_url = reverse('admin:auth_group_change', args=[group.pk])

        for url, invalid, valid in (
            (user_url, self.payload(username=''), self.payload(first_name='Updated')),
            (group_url, {'name': ''}, {'name': 'Dispatch operations'}),
        ):
            with self.subTest(url=url):
                standalone = self.client.get(url)
                self.assertEqual(standalone['X-Frame-Options'], 'DENY')
                self.assertNotContains(standalone, '.submit-row { display: none !important; }')
                dialog = self.client.get(url + params)
                self.assertEqual(dialog['X-Frame-Options'], 'SAMEORIGIN')
                self.assertContains(dialog, '.submit-row { display: none !important; }')
                self.assertContains(dialog, 'name="_save"')
                response = self.client.post(url + params, {**invalid, '_popup': '1'})
                self.assertTrue(response.context['adminform'].form.errors)
                self.assertContains(response, '.submit-row { display: none !important; }')
                self.assertNotContains(response, 'id="account-dialog-saved"')
                response = self.client.post(url + params, {**valid, '_popup': '1'})
                self.assertContains(response, 'id="account-dialog-saved"')

        self.target.refresh_from_db()
        group.refresh_from_db()
        self.assertEqual(self.target.first_name, 'Updated')
        self.assertEqual(group.name, 'Dispatch operations')

    def test_inline_active_updates_only_account_status_and_enforces_permissions(self):
        url = reverse('admin:auth_user_set_active', args=[self.target.pk])
        super_url = reverse('admin:auth_user_set_active', args=[self.superuser.pk])
        profile_id = CalculatorUserProfile.objects.get(user=self.target).pk

        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(super_url, {'active': '0'}).status_code, 403)
        for active in (False, True):
            response = self.client.post(url, {'active': str(int(active))})
            self.assertEqual(response.json(), {'active': active})
            self.target.refresh_from_db()
            self.assertEqual(self.target.is_active, active)
            self.assertEqual(CalculatorUserProfile.objects.get(user=self.target).pk, profile_id)

        self.client.force_login(self.superuser)
        self.assertEqual(self.client.post(super_url, {'active': '0'}).status_code, 400)

    def test_superuser_promotes_and_demotes_with_required_normal_role(self):
        self.client.force_login(self.superuser)
        url = self.user_url(self.target)
        response = self.client.post(url, self.payload(is_superuser='on', primary_access_group=''))
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_superuser)
        self.assertTrue(self.target.is_staff)
        response = self.client.post(url, self.payload(primary_access_group=''))
        self.assertEqual(response.status_code, 200)
        self.assertFormError(response.context['adminform'].form, 'primary_access_group',
                             'Select one primary access group.')
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_superuser)
        response = self.client.post(url, self.payload())
        self.assertEqual(response.status_code, 302)
        self.target.refresh_from_db()
        self.assertFalse(self.target.is_superuser)
        self.assertFalse(self.target.is_staff)
        self.assertEqual(primary_access_group_for(self.target), STEADFAST_USERS_GROUP)
