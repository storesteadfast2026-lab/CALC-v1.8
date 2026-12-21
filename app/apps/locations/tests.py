import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.clients.models import Client, Customer
from apps.locations.models import FromAddress, FromAddressCustomer


class FromAddressAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser('admin', 'admin@example.com')
        cls.first_customer = Client.objects.create(code='FIRST', name='First Customer')
        cls.second_customer = Client.objects.create(code='SECOND', name='Second Customer')
        cls.other_customer = Client.objects.create(code='OTHER', name='Other Customer')

    def setUp(self):
        self.client.force_login(self.admin)
        self.add_url = reverse('admin:locations_fromaddress_add')
        self.address_data = {
            'name': 'Dispatch warehouse', 'suburb': 'Woodville North', 'state': 'SA',
            'postcode': '5012', 'country': 'Australia', 'active': 'on',
        }

    def test_add_address_for_two_customers(self):
        response = self.client.post(self.add_url, {
            **self.address_data,
            'customers': [self.first_customer.pk, self.second_customer.pk],
        })

        self.assertEqual(response.status_code, 302)
        address = FromAddress.objects.get(name=self.address_data['name'])
        self.assertEqual(FromAddress.objects.for_customer(self.first_customer).get(), address)
        self.assertEqual(FromAddress.objects.for_customer(self.second_customer).get(), address)
        self.assertFalse(FromAddress.objects.for_customer(self.other_customer).exists())
        self.assertIsNone(address.client_id)
        change_url = reverse('admin:locations_fromaddress_change', args=[address.pk])
        form = self.client.get(change_url).context['adminform'].form
        self.assertCountEqual(form.initial['customers'], [self.first_customer.pk, self.second_customer.pk])
        self.assertIn('default_customers', form.fields)
        self.assertNotIn('default_for_all', form.fields)

    def test_all_customers_can_use_the_address_including_new_customers(self):
        response = self.client.post(self.add_url, {
            **self.address_data, 'available_to_all': 'on',
        })

        self.assertEqual(response.status_code, 302)
        new_customer = Client.objects.create(code='NEW', name='New Customer')
        address = FromAddress.objects.get(available_to_all=True)
        self.assertEqual(FromAddress.objects.for_customer(self.first_customer).get(), address)
        self.assertEqual(FromAddress.objects.for_customer(new_customer).get(), address)

    def test_customer_links_list_assigned_and_shared_addresses(self):
        customer = Customer.objects.create(
            code='FIRST', name='First Customer', linked_client=self.first_customer, source_row_number=1,
        )
        unlinked = Customer.objects.create(code='NEW', name='New Customer', source_row_number=2)
        inactive_account = Client.objects.create(code='OFF', name='Inactive', quoting_enabled=False)
        inactive = Customer.objects.create(code='OFF', name='Inactive', linked_client=inactive_account,
                                           source_row_number=3)
        assigned = FromAddress.objects.create(name='Assigned address')
        shared = FromAddress.objects.create(name='Shared address', available_to_all=True)
        unrelated = FromAddress.objects.create(name='Other address')
        FromAddressCustomer.objects.create(address=assigned, customer=self.first_customer, is_default=True)
        FromAddressCustomer.objects.create(address=unrelated, customer=self.other_customer)
        address_list = reverse('admin:locations_fromaddress_changelist')
        customer_address_url = f'{address_list}?customer={customer.pk}'

        customer_list = self.client.get(reverse('admin:clients_customer_changelist'))
        columns = customer_list.context['cl'].list_display
        self.assertEqual(columns[columns.index('name') + 1], 'from_addresses')
        self.assertContains(customer_list, '<div class="text"><span>Addresses</span></div>', html=True)
        self.assertContains(customer_list, f'<a href="{customer_address_url}">View</a>', html=True)
        customer_detail = self.client.get(reverse('admin:clients_customer_change', args=[customer.pk]))
        self.assertContains(customer_detail, f'<a href="{customer_address_url}">View Addresses</a>', html=True)

        response = self.client.get(customer_address_url)
        self.assertCountEqual(response.context['cl'].result_list, [assigned, shared])
        self.assertNotContains(response, 'Default for')
        self.assertContains(response, str(customer))
        self.assertNotContains(customer_list, f'{address_list}?customer={inactive.pk}')
        for hidden in (unlinked, inactive):
            scoped = self.client.get(address_list, {'customer': hidden.pk})
            self.assertQuerySetEqual(scoped.context['cl'].result_list, [])
        self.assertQuerySetEqual(self.client.get(address_list, {'customer': 'invalid'}).context['cl'].result_list, [])
        self.assertCountEqual(self.client.get(address_list).context['cl'].result_list, [assigned, shared, unrelated])

    def test_limit_a_previously_global_default_to_one_customer(self):
        address = FromAddress.objects.create(name='Shared depot', available_to_all=True, default_for_all=True)
        change_url = reverse('admin:locations_fromaddress_change', args=[address.pk])
        response = self.client.post(change_url, {
            **self.address_data, 'customers': [self.first_customer.pk],
        })

        self.assertEqual(response.status_code, 302)
        self.assertEqual(FromAddress.objects.for_customer(self.first_customer).get(), address)
        self.assertFalse(FromAddress.objects.for_customer(self.second_customer).exists())

    def test_edit_legacy_imported_origin_without_inventing_location_details(self):
        origin = FromAddress.objects.create(client=self.first_customer, name='Imported origin', is_default=True)
        FromAddressCustomer.objects.create(address=origin, customer=self.first_customer, is_default=True)
        change_url = reverse('admin:locations_fromaddress_change', args=[origin.pk])

        response = self.client.post(change_url, {
            'name': origin.name, 'country': origin.country, 'active': 'on',
            'customers': [self.first_customer.pk, self.second_customer.pk],
            'default_customers': [self.first_customer.pk],
        })

        self.assertEqual(response.status_code, 302)
        origin.refresh_from_db()
        self.assertEqual((origin.client_id, origin.is_default, origin.postcode), (self.first_customer.pk, True, ''))
        self.assertEqual(FromAddress.objects.for_customer(self.second_customer).get(), origin)
        self.assertTrue(origin.assignments.get(customer=self.first_customer).is_default)

    def test_change_default_for_one_customer_without_affecting_other_customers(self):
        old_origin = FromAddress.objects.create(name='Old depot', available_to_all=True)
        new_origin = FromAddress.objects.create(name='New depot', available_to_all=True)
        inactive = Client.objects.create(code='OFF', name='Inactive', quoting_enabled=False)
        for customer in (self.first_customer, self.second_customer):
            FromAddressCustomer.objects.create(address=old_origin, customer=customer, is_default=True)
        FromAddressCustomer.objects.create(address=new_origin, customer=inactive, is_default=True)
        change_url = reverse('admin:locations_fromaddress_change', args=[new_origin.pk])
        form = self.client.get(change_url).context['adminform'].form
        for field in ('customers', 'default_customers'):
            self.assertFalse(form.fields[field].queryset.filter(pk=inactive.pk).exists())

        response = self.client.post(change_url, {
            **self.address_data, 'available_to_all': 'on', 'default_customers': [self.first_customer.pk],
        })

        self.assertEqual(response.status_code, 302)
        self.assertFalse(old_origin.assignments.get(customer=self.first_customer).is_default)
        self.assertTrue(new_origin.assignments.get(customer=self.first_customer).is_default)
        self.assertTrue(old_origin.assignments.get(customer=self.second_customer).is_default)
        self.assertTrue(new_origin.assignments.get(customer=inactive).is_default)

    def test_address_requires_customers_or_access_for_all(self):
        response = self.client.post(self.add_url, self.address_data)

        self.assertFormError(
            response.context['adminform'].form, 'customers',
            'Choose at least one Customer or select All Calculator Customers.',
        )
        self.assertFalse(FromAddress.objects.exists())


    def test_bulk_address_workspace_assigns_and_moves_defaults_for_selected_customers(self):
        old_address = FromAddress.objects.create(name='Old depot')
        new_address = FromAddress.objects.create(name='New depot', suburb='WOODVILLE NORTH', postcode='5012')
        extra_address = FromAddress.objects.create(name='Extra depot')
        for customer in (self.first_customer, self.second_customer, self.other_customer):
            FromAddressCustomer.objects.create(address=old_address, customer=customer, is_default=True)
        url = reverse('admin:locations_fromaddress_bulk_assignments')
        response = self.client.get(url)
        self.assertEqual(response.context['title'], 'From Addresses')
        self.assertNotContains(response, 'From Addresses 2')
        self.assertNotContains(response, 'Select Customer to View')
        self.assertNotContains(response, 'Calculator preview')
        self.assertContains(response, 'Save assignments')
        self.assertContains(response, f'<a href="{url}" aria-current="page">From Addresses</a>', html=True, count=1)
        old_url = reverse('admin:locations_fromaddress_changelist')
        self.assertNotContains(response, f'href="{old_url}"')
        self.assertContains(response, 'data-address=', count=3)
        self.assertContains(response, '<span>New depot</span>', html=True)
        self.assertNotContains(response, 'Remove this address')
        selected = [self.first_customer.pk, self.second_customer.pk]

        response = self.client.post(url, {'changes': json.dumps([
            [selected[0], new_address.pk, 'default'],
            [selected[0], extra_address.pk, 'default'],
        ])})
        self.assertFormError(response.context['form'], 'changes', 'Choose one default address per customer.')
        self.assertFalse(new_address.assignments.exists())

        changes = [
            [selected[0], new_address.pk, 'default'],
            [selected[1], new_address.pk, 'default'],
            [selected[0], old_address.pk, 'remove'],
            [selected[1], extra_address.pk, 'add'],
        ]
        for _ in range(2):
            response = self.client.post(url, {'changes': json.dumps(changes)})
            self.assertRedirects(response, url)
        self.assertCountEqual(
            new_address.assignments.filter(is_default=True).values_list('customer_id', flat=True), selected,
        )
        self.assertCountEqual(extra_address.assignments.values_list('customer_id', flat=True), [selected[1]])
        self.assertCountEqual(old_address.assignments.values_list('customer_id', flat=True), [
            self.second_customer.pk, self.other_customer.pk,
        ])
        self.assertEqual(old_address.assignments.get(is_default=True).customer, self.other_customer)
        response = self.client.get(url)
        state = response.context['assignment_state'][self.first_customer.pk]
        self.assertEqual(state, {'default': new_address.pk, 'address_ids': [new_address.pk]})

    def test_bulk_removal_keeps_defaults_and_shared_access(self):
        address = FromAddress.objects.create(name='Customer depot')
        shared = FromAddress.objects.create(name='Shared depot', available_to_all=True)
        FromAddressCustomer.objects.create(address=address, customer=self.first_customer, is_default=True)
        FromAddressCustomer.objects.create(address=address, customer=self.second_customer)
        FromAddressCustomer.objects.create(address=shared, customer=self.second_customer)
        url = reverse('admin:locations_fromaddress_bulk_assignments')

        response = self.client.post(url, {'changes': json.dumps([
            [self.first_customer.pk, address.pk, 'remove'],
            [self.second_customer.pk, address.pk, 'remove'],
        ])}, follow=True)
        self.assertContains(response, 'Choose another default address')
        self.assertEqual(address.assignments.get().customer, self.first_customer)
        response = self.client.post(url, {'changes': json.dumps([
            [self.second_customer.pk, shared.pk, 'remove'],
        ])})
        self.assertFormError(response.context['form'], None,
                             'Shared addresses are available to all customers.')
        self.assertTrue(shared.assignments.filter(customer=self.second_customer).exists())

    def test_bulk_rejects_customers_who_cannot_quote_and_requires_change_permission(self):
        from django.contrib.auth.models import Group, Permission

        from apps.authentication_gateway.models import CalculatorUserProfile
        from apps.authentication_gateway.services import ADMINISTRATORS_GROUP

        address = FromAddress.objects.create(name='Customer depot')
        inactive = Client.objects.create(code='OFF', name='Inactive', quoting_enabled=False)
        url = reverse('admin:locations_fromaddress_bulk_assignments')
        payload = {'changes': json.dumps([
            [self.first_customer.pk, address.pk, 'default'],
            [inactive.pk, address.pk, 'default'],
        ])}
        response = self.client.post(url, payload)
        self.assertFormError(response.context['form'], None,
                             'Some selected customers are no longer available for quoting. Refresh and try again.')
        self.assertFalse(address.assignments.exists())

        viewer = get_user_model().objects.create_user('viewer', is_staff=True)
        viewer.groups.add(Group.objects.create(name=ADMINISTRATORS_GROUP))
        CalculatorUserProfile.objects.create(
            user=viewer,
            role=CalculatorUserProfile.Role.INTERNAL_USER,
            client_scope=CalculatorUserProfile.ClientScope.ALL_CLIENTS,
        )
        viewer.user_permissions.add(Permission.objects.get(
            content_type__app_label='locations', codename='view_fromaddress',
        ))
        self.client.force_login(viewer)
        self.assertNotContains(self.client.get(reverse('admin:index')), f'href="{url}"')
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, payload).status_code, 403)
