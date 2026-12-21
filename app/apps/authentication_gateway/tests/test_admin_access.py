from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.authentication_gateway.models import CalculatorUserProfile
from apps.authentication_gateway.services import ADMINISTRATORS_GROUP
from apps.clients.models import Client


class DjangoAdminAccessMiddlewareTests(TestCase):
    def setUp(self):
        self.client_record = Client.objects.create(code='STH', name='STH')
        self.User = get_user_model()

    def _staff_user(self, email, scope):
        user = self.User.objects.create_user(
            username=email,
            email=email,
            password='test-pass',
            is_staff=True,
        )
        profile = CalculatorUserProfile.objects.create(
            user=user,
            role=CalculatorUserProfile.Role.INTERNAL_USER,
            client_scope=scope,
        )
        if scope == CalculatorUserProfile.ClientScope.SELECTED_CLIENTS:
            profile.allowed_clients.add(self.client_record)
        return user

    def test_staff_flag_alone_is_rejected(self):
        user = self._staff_user(
            'staff@example.com',
            CalculatorUserProfile.ClientScope.ALL_CLIENTS,
        )
        self.client.force_login(user)
        response = self.client.get(reverse('admin:index'))
        self.assertEqual(response.status_code, 403)

    def test_selected_client_staff_is_rejected_even_with_group(self):
        user = self._staff_user(
            'selected@example.com',
            CalculatorUserProfile.ClientScope.SELECTED_CLIENTS,
        )
        group = Group.objects.create(name=ADMINISTRATORS_GROUP)
        user.groups.add(group)
        self.client.force_login(user)
        response = self.client.get(reverse('admin:index'))
        self.assertEqual(response.status_code, 403)

    def test_approved_django_administrator_can_open_admin(self):
        call_command('setup_access_roles', stdout=StringIO())
        user = self._staff_user(
            'admin@example.com',
            CalculatorUserProfile.ClientScope.ALL_CLIENTS,
        )
        user.groups.add(Group.objects.get(name=ADMINISTRATORS_GROUP))
        self.client.force_login(user)
        response = self.client.get(reverse('admin:index'))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(user.has_perm('imports.activate_fuel'))
        self.assertTrue(
            user.has_perm('imports.run_ftp_import_configuration')
        )
        self.assertTrue(user.has_perm('imports.change_ftpimportschedule'))
        self.assertFalse(user.has_perm('auth.change_user'))
        for app_label, model_name in (('freight', 'calculationattempt'), ('saved_estimates', 'savedestimate')):
            with self.subTest(model=model_name):
                self.assertTrue(user.has_perm(f'{app_label}.view_{model_name}'))
                for action in ('add', 'change', 'delete'):
                    self.assertFalse(user.has_perm(f'{app_label}.{action}_{model_name}'))
                self.assertEqual(self.client.get(reverse(f'admin:{app_label}_{model_name}_changelist')).status_code, 200)


class AdminSidebarSettingsTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='super'))

    def test_index_uses_the_same_menu_groups_as_the_sidebar(self):
        response = self.client.get(reverse('admin:index'))
        self.assertTemplateUsed(response, 'admin/calculator_index.html')
        self.assertContains(response, 'Recent actions')
        main_menu, settings = response.content.decode().split('id="admin-index-settings"', 1)
        self.assertIn(reverse('admin:rates_freightzone_changelist'), main_menu)
        for app in ('rates', 'auth', 'authentication_gateway'):
            self.assertNotContains(response, f'<div class="app-{app} ')
        self.assertIn('<div class="app-audit module', main_menu)
        self.assertNotContains(response, f'href="{reverse("admin:audit_useractivity_changelist")}"')
        for route in (
            'admin:freight_calculationattempt_changelist',
            'admin:audit_auditevent_changelist',
        ):
            href = f'href="{reverse(route)}"'
            self.assertIn(href, main_menu)
            self.assertNotIn(href, settings)
        self.assertIn(f'href="{reverse("admin:auth_user_changelist")}"', settings)
        self.assertIn(f'href="{reverse("admin:auth_user_add")}" class="addlink"', settings)

    def test_sidebar_omits_rates_and_ends_with_settings_links(self):
        response = self.client.get(reverse('admin:rates_freightzone_changelist'))
        self.assertContains(response, '<div class="module" id="admin-sidebar-settings">')
        sidebar = response.content.decode().split('id="nav-sidebar"', 1)[1].split('</nav>', 1)[0]
        main_menu, settings = sidebar.split('<div class="module" id="admin-sidebar-settings">', 1)
        self.assertIn(reverse('admin:rates_freightzone_changelist'), main_menu)
        self.assertNotIn('<div class="app-rates ', main_menu)
        self.assertNotIn('class="app-', settings)
        self.assertEqual(settings.count('<caption>'), 1)
        self.assertIn('<caption>Settings</caption>', settings)
        self.assertIn('>Users &amp; Groups</a>', settings)
        self.assertNotIn(f'href="{reverse("admin:auth_group_changelist")}"', sidebar)
        positions = []
        for url in (
            reverse('admin:auth_user_changelist'),
            reverse('admin:login_security'),
            reverse('admin:authentication_gateway_interfacesettings_change', args=(1,)),
        ):
            href = f'href="{url}"'
            self.assertIn(href, settings)
            self.assertNotIn(href, main_menu)
            positions.append(settings.index(href))
        self.assertEqual(positions, sorted(positions))
        audit = main_menu.split('<div class="app-audit module', 1)[1].split('</div>', 1)[0]
        self.assertNotIn(f'href="{reverse("admin:audit_useractivity_changelist")}"', sidebar)
        for route in (
            'admin:freight_calculationattempt_changelist',
            'admin:audit_auditevent_changelist',
        ):
            href = f'href="{reverse(route)}"'
            self.assertIn(href, audit)
            self.assertNotIn(href, settings)

    def test_rates_index_and_standalone_carrier_charge_urls_are_unavailable(self):
        rates_url = reverse('admin:app_list', kwargs={'app_label': 'rates'})
        self.assertEqual(self.client.get(rates_url).status_code, 404)
        for model in ('carrieroverlengthbreak', 'carriertailgatecharge'):
            for suffix in ('', 'add/', '1/change/', '1/delete/', '1/history/'):
                path = f'{rates_url}{model}/{suffix}'
                with self.subTest(path=path):
                    self.assertEqual(self.client.get(path).status_code, 404)

    def test_settings_and_audit_highlight_current_page(self):
        for url in ('admin:auth_user_changelist', 'admin:freight_calculationattempt_changelist'):
            with self.subTest(url=url):
                path = reverse(url)
                response = self.client.get(path)
                self.assertContains(response, f'href="{path}" aria-current="page"')
