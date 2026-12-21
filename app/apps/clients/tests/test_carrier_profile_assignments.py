import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.carriers.models import Carrier, CarrierService, ClientCarrierConfig
from apps.clients.admin import CustomerAdmin
from apps.clients.models import Client, Customer, CustomerCarrierProfileAssignment


class CarrierProfileAssignmentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser(username='assignment-admin')
        cls.staff = get_user_model().objects.create_user(username='assignment-staff', is_staff=True)
        account = Client.objects.create(code='STH', name='STH')
        cls.sth = Customer.objects.create(code='STH', name='STH', source_row_number=1, linked_client=account)
        cls.bab = Customer.objects.create(code='BAB', name='BAB', source_row_number=2)
        cls.second = Customer.objects.create(code='OTHER', name='Other', source_row_number=3)
        cls.special = Customer.objects.create(code='*', name='Special', source_row_number=4, is_special=True)
        carrier = Carrier.objects.create(code='TEAMEX', name='Team Global Express')
        road = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        general = CarrierService.objects.create(carrier=carrier, service_code='GENERAL')
        cls.road = ClientCarrierConfig.objects.create(client=account, carrier_service=road, ratecard='1115')
        cls.general = ClientCarrierConfig.objects.create(client=account, carrier_service=general, ratecard='1115')
        for service in (road, general):
            CustomerCarrierProfileAssignment.objects.create(
                customer=cls.sth, profile_account=account, carrier_service=service,
            )

    def setUp(self):
        self.client.force_login(self.admin)
        self.by_customer = reverse('admin:clients_customer_changelist')
        self.by_profile = reverse('admin:clients_customer_customers_by_profile')

    def test_unified_list_keeps_the_native_header_and_reverse_page(self):
        response = self.client.get(self.by_customer)
        self.assertNotContains(response, 'Carrier Profiles by Customer')
        self.assertContains(response, 'Customers by Carrier Profile')
        self.assertContains(response, 'TEAMEX GENERAL, TEAMEX ROAD')
        self.assertContains(response, 'id="action-toggle"')
        self.assertContains(response, 'name="_selected_action"')
        self.assertSetEqual(set(response.context['profile_filtered_customers'].values()), {'BAB', 'OTHER', 'STH'})
        legacy = reverse('admin:clients_customer_profiles_by_customer')
        self.assertRedirects(self.client.get(legacy, {'search': 'BAB', 'carrier_filter': 'TEAMEX'}),
                             f'{self.by_customer}?q=BAB&carrier_filter=TEAMEX')

    def test_sidebar_highlights_only_the_open_customer_page(self):
        customers = reverse('admin:clients_customer_changelist')
        customer_detail = reverse('admin:clients_customer_change', args=[self.sth.pk])
        for path, expected in ((customers, customers), (customer_detail, customers), (self.by_profile, self.by_profile)):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                sidebar = response.content.decode().split('id="nav-sidebar"', 1)[1].split('</nav>', 1)[0]
                self.assertEqual(sidebar.count(' current-model"'), 1)
                self.assertEqual(sidebar.count('aria-current="page"'), 1)
                self.assertIn(f'href="{expected}" aria-current="page"', sidebar)

    def test_carrier_codes_in_right_filter_combine_with_customer_search(self):
        Carrier.objects.create(code='IPEC', name='Team Global IPEC')
        carrier = Carrier.objects.create(code='MACHIPEC', name='Machship IPEC')
        service = CarrierService.objects.create(carrier=carrier, service_code='ROAD')
        CustomerCarrierProfileAssignment.objects.create(
            customer=self.sth, profile_account=self.road.client, carrier_service=service,
        )

        response = self.client.get(self.by_customer, {'q': 'STH', 'quoting': 'yes'})
        filters = response.content.decode().split('id="changelist-filter"', 1)[1]
        carrier_links = filters.split('data-filter-title="Carrier code"', 1)[1].split('</details>', 1)[0]
        self.assertIn('carrier_filter=IPEC&amp;q=STH&amp;quoting=yes', carrier_links)
        self.assertIn('carrier_filter=TEAMEX&amp;q=STH&amp;quoting=yes', carrier_links)

        for code, expected in (('IPEC', set()), ('TEAMEX', {'STH'})):
            with self.subTest(code=code):
                response = self.client.get(self.by_customer, {'carrier_filter': code, 'q': 'STH', 'quoting': 'yes'})
                self.assertSetEqual(set(response.context['profile_filtered_customers'].values()), expected)
                self.assertContains(response, f'<input type="hidden" name="carrier_filter" value="{code}">', html=True)

    @patch.object(CustomerAdmin, 'list_per_page', 1)
    def test_select_all_filtered_includes_customers_on_other_pages(self):
        response = self.client.get(self.by_customer, {'quoting': 'no', 'is_special__exact': '0'})
        matched = set(response.context['profile_filtered_customers'].values())
        visible = set(response.context['profile_page_customers'].values())
        self.assertSetEqual(matched, {'BAB', 'OTHER'})
        self.assertSetEqual(visible, {'BAB'})

    def test_both_screens_show_carriers_without_assignable_profiles(self):
        ipec = Carrier.objects.create(code='IPEC', name='Team Global IPEC')
        CarrierService.objects.create(carrier=ipec, service_code='ROAD')
        machipe = Carrier.objects.create(code='MACHIPE', name='Machship IPEC')
        service = CarrierService.objects.create(carrier=machipe, service_code='ROAD')
        inactive = ClientCarrierConfig.objects.create(client=self.road.client, carrier_service=service, active=False)

        response = self.client.get(self.by_customer)
        self.assertContains(response, 'No profile configured')
        self.assertContains(response, f'data-profile="{self.road.pk}"')
        self.assertContains(response, '<span>TEAMEX ROAD</span>', html=True)
        self.assertNotContains(response, 'Ratecard 1115 · STH')
        self.assertContains(response, 'Save assignments', count=1)
        self.assertNotContains(response, 'name="profile_operation"')

        response = self.client.get(self.by_profile)
        rows = {row['code']: row for row in response.context['rows']}
        self.assertFalse(rows['IPEC']['selectable'])
        self.assertTrue(rows['MACHIPE ROAD']['selectable'])
        self.assertTrue(rows['TEAMEX ROAD']['selectable'])
        self.assertTrue(rows['TEAMEX GENERAL']['selectable'])

        response = self.client.post(self.by_customer, {
            'customers': [self.bab.pk], 'profiles': inactive.pk, 'profile_operation': 'assign',
        })
        self.assertEqual(response.status_code, 302)
        self.assertTrue(CustomerCarrierProfileAssignment.objects.filter(
            customer=self.bab, carrier_service=service,
        ).exists())

    def test_assign_one_profile_to_several_customers_and_retry(self):
        initial_configs = list(ClientCarrierConfig.objects.values())
        customer_ids = [self.bab.pk, self.second.pk, self.sth.pk]
        data = {'customers': customer_ids, 'profiles': self.road.pk, 'profile_operation': 'assign'}
        for _ in range(2):
            response = self.client.post(f'{self.by_customer}?q=BAB&carrier_filter=TEAMEX', data, follow=True)
            self.assertEqual(response.status_code, 200)
            self.assertSetEqual(set(response.context['profile_filtered_customers'].values()), {'BAB'})
            self.assertEqual(response.context['cl'].query, 'BAB')
            self.assertEqual(response.context['carrier_filter'], 'TEAMEX')
        self.assertQuerySetEqual(
            CustomerCarrierProfileAssignment.objects.filter(carrier_service=self.road.carrier_service)
            .values_list('customer__code', flat=True),
            ['BAB', 'OTHER', 'STH'], ordered=False,
        )
        self.assertContains(self.client.get(self.by_profile), 'BAB, OTHER, STH')
        road_config = reverse('admin:carriers_clientcarrierconfig_change', args=[self.road.pk])
        general_config = reverse('admin:carriers_clientcarrierconfig_change', args=[self.general.pk])
        self.assertContains(self.client.get(road_config), '<div class="readonly">BAB, OTHER, STH</div>', html=True)
        response = self.client.get(general_config)
        self.assertContains(response, '<div class="readonly">STH</div>', html=True)
        self.assertNotContains(response, 'name="active"')
        self.assertNotContains(self.client.get(reverse('admin:carriers_clientcarrierconfig_add')), 'name="active"')
        self.assertEqual(list(ClientCarrierConfig.objects.values()), initial_configs)
        self.bab.refresh_from_db()
        self.assertIsNone(self.bab.linked_client_id)

    def test_assign_separate_profiles_with_the_same_ratecard(self):
        data = {'customers': self.bab.pk, 'profiles': [self.road.pk, self.general.pk]}
        response = self.client.post(self.by_profile, data, follow=True)
        self.assertSetEqual(set(response.context['selected_ids']), {str(self.road.pk), str(self.general.pk)})
        self.assertEqual(response.context['single_field'].value(), str(self.bab.pk))
        self.assertQuerySetEqual(
            CustomerCarrierProfileAssignment.objects.filter(customer=self.bab).values_list(
                'carrier_service__service_code', flat=True,
            ), ['GENERAL', 'ROAD'], ordered=False,
        )
        self.assertContains(self.client.get(self.by_customer), 'TEAMEX GENERAL, TEAMEX ROAD', count=2)

    def test_save_assignments_and_removals_together(self):
        assignment = CustomerCarrierProfileAssignment.objects.create(
            customer=self.bab, profile_account=self.road.client, carrier_service=self.road.carrier_service,
        )
        membership = self.client.get(self.by_customer).context['profile_membership']
        self.assertSetEqual(set(membership[self.road.pk]), {self.sth.pk, self.bab.pk})
        response = self.client.post(f'{self.by_customer}?q=BAB&carrier_filter=TEAMEX', {
            'customers': [self.bab.pk, self.second.pk],
            'profile_changes': json.dumps([
                [self.bab.pk, self.road.pk, False],
                [self.second.pk, self.general.pk, True],
            ]),
        }, follow=True)
        self.assertContains(response, 'Assignments added: 1.')
        self.assertContains(response, 'Assignments removed: 1.')
        self.assertEqual(response.context['cl'].query, 'BAB')
        self.assertEqual(response.context['carrier_filter'], 'TEAMEX')
        self.assertIn(self.bab.pk, response.context['profile_page_customers'])
        self.assertFalse(CustomerCarrierProfileAssignment.objects.filter(pk=assignment.pk).exists())
        self.assertEqual(response.context['profile_membership'][self.road.pk], [self.sth.pk])
        self.assertSetEqual(set(response.context['profile_membership'][self.general.pk]),
                            {self.sth.pk, self.second.pk})

    def test_invalid_profile_change_rejects_whole_submission(self):
        response = self.client.post(self.by_customer, {
            'customers': [self.bab.pk],
            'profile_changes': json.dumps([
                [self.bab.pk, self.road.pk, True],
                [self.sth.pk, self.road.pk, False],
            ]),
        }, follow=True)
        self.assertContains(response, 'Invalid carrier profile change.')
        self.assertFalse(CustomerCarrierProfileAssignment.objects.filter(customer=self.bab).exists())
        self.assertTrue(CustomerCarrierProfileAssignment.objects.filter(
            customer=self.sth, carrier_service=self.road.carrier_service,
        ).exists())

    def test_unassign_one_profile_from_several_customers_and_retry(self):
        initial_configs = list(ClientCarrierConfig.objects.values())
        customer_ids = [self.bab.pk, self.second.pk, self.sth.pk]
        data = {'customers': customer_ids, 'profiles': self.road.pk, 'profile_operation': 'assign'}
        self.client.post(self.by_customer, data)
        self.client.post(self.by_customer, {
            'customers': [self.bab.pk], 'profiles': self.general.pk, 'profile_operation': 'assign',
        })

        url = f'{self.by_customer}?carrier_filter=TEAMEX'
        response = self.client.post(url, {**data, 'profile_operation': 'unassign'}, follow=True)
        self.assertContains(response, 'Assignments removed: 3.')
        self.assertEqual(response.context['carrier_filter'], 'TEAMEX')
        self.assertSetEqual(set(response.context['profile_page_customers'].values()), {'BAB', 'OTHER', 'STH'})
        self.assertSetEqual(set(response.context['profile_filtered_customers'].values()), {'BAB', 'STH'})
        displayed = {row.code: [link.carrier_service.service_code for link in row.list_profile_assignments]
                     for row in response.context['cl'].result_list}
        self.assertEqual(displayed, {'BAB': ['GENERAL'], 'OTHER': [], 'STH': ['GENERAL']})
        road_config = reverse('admin:carriers_clientcarrierconfig_change', args=[self.road.pk])
        response = self.client.get(road_config)
        self.assertNotContains(response, '<div class="readonly">STH</div>', html=True)
        self.assertIsNone(response.context['adminform'].model_admin.assigned_customers(self.road))

        response = self.client.post(url, {**data, 'profile_operation': 'unassign'}, follow=True)
        self.assertContains(response, 'No assignment saved in Customers: 3.')
        self.assertEqual(list(ClientCarrierConfig.objects.values()), initial_configs)

    def test_unassign_several_profiles_from_one_customer(self):
        data = {'customers': self.bab.pk, 'profiles': [self.road.pk, self.general.pk], 'search': 'teamex'}
        self.client.post(self.by_profile, data)
        self.client.post(self.by_customer, {
            'customers': [self.second.pk], 'profiles': self.road.pk, 'profile_operation': 'assign',
        })

        response = self.client.post(self.by_profile, {**data, 'operation': 'unassign'}, follow=True)
        self.assertContains(response, 'Assignments removed: 2.')
        self.assertSetEqual(set(response.context['selected_ids']), {str(self.road.pk), str(self.general.pk)})
        self.assertEqual(response.context['single_field'].value(), str(self.bab.pk))
        self.assertEqual(response.context['search'], 'teamex')
        self.assertQuerySetEqual(
            CustomerCarrierProfileAssignment.objects.exclude(customer=self.sth).values_list('customer__code', flat=True),
            ['OTHER'],
        )

    def test_rejects_unauthorized_and_ineligible_assignments(self):
        response = self.client.post(self.by_customer, {
            'customers': [self.bab.pk, self.special.pk], 'profiles': self.road.pk, 'profile_operation': 'assign',
        }, follow=True)
        self.assertContains(response, 'Select a valid choice')
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.by_profile).status_code, 403)
        self.assertEqual(self.client.post(self.by_profile, {
            'customers': self.bab.pk, 'profiles': [self.road.pk],
        }).status_code, 403)
        self.assertFalse(CustomerCarrierProfileAssignment.objects.exclude(customer=self.sth).exists())

    def test_reimported_profile_keeps_assignment(self):
        self.client.post(self.by_customer, {
            'customers': [self.bab.pk], 'profiles': self.road.pk, 'profile_operation': 'assign',
        })
        account, service = self.road.client, self.road.carrier_service
        self.road.delete()
        self.assertContains(self.client.get(self.by_profile), 'Profile unavailable')
        ClientCarrierConfig.objects.create(client=account, carrier_service=service, ratecard='1115')
        response = self.client.get(self.by_profile)
        self.assertNotContains(response, 'Profile unavailable')
        self.assertContains(response, 'BAB, STH')
