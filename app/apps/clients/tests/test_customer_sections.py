from django.contrib.admin.models import DELETION, LogEntry
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.carriers.models import Carrier, CarrierService
from apps.clients.models import (
    Client, CommercialCustomer, Customer, CustomerCarrierProfileAssignment, CustomerSection, FreightCalculator,
)


class CustomerSectionsTests(TestCase):
    def make_customer(self, code, row):
        return Customer.objects.create(code=code, name=code, source_row_number=row)

    def test_two_sections_one_customer_without_calculator(self):
        commercial = CommercialCustomer.objects.create(code='PON', name='PON')
        a = self.make_customer('PON', 1)
        b = self.make_customer('PBP', 2)
        CustomerSection.objects.create(commercial_customer=commercial, source_customer=a)
        CustomerSection.objects.create(commercial_customer=commercial, source_customer=b)
        self.assertEqual(commercial.sections.count(), 2)
        self.assertEqual(Client.objects.count(), 0)
        self.assertIsNone(a.linked_client_id)

    def test_a_section_cannot_belong_to_two_commercial_customers(self):
        source = self.make_customer('PBP', 1)
        first = CommercialCustomer.objects.create(code='PON', name='PON')
        second = CommercialCustomer.objects.create(code='OTHER', name='Other')
        CustomerSection.objects.create(commercial_customer=first, source_customer=source)
        with self.assertRaises(ValidationError):
            CustomerSection.objects.create(commercial_customer=second, source_customer=source)

    def test_special_customer_cannot_be_section(self):
        source = Customer.objects.create(code='*', name='Special', is_special=True, source_row_number=1)
        commercial = CommercialCustomer.objects.create(code='PON', name='PON')
        with self.assertRaises(ValidationError):
            CustomerSection.objects.create(commercial_customer=commercial, source_customer=source)


class CommercialCustomerAdminTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('admin', 'admin@example.com'))
        self.commercial = CommercialCustomer.objects.create(code='ABC', name='Example company')
        self.abc = Customer.objects.create(code='ABC', name='Original account', source_row_number=1)
        self.ccs = Customer.objects.create(code='CCS', name='Second account', source_row_number=2)
        CustomerSection.objects.create(commercial_customer=self.commercial, source_customer=self.abc)
        self.change_url = reverse('admin:clients_commercialcustomer_change', args=[self.commercial.pk])
        self.search_url = reverse('admin:clients_commercialcustomer_code_search')
        self.customers_url = reverse('admin:clients_customer_changelist')
        self.groups_url = reverse('admin:clients_commercialcustomer_changelist')
        self.workspace_url = reverse('admin:clients_customer_commercial_group')

    def confirm_association(self, review, customers, **fields):
        return self.client.post(self.customers_url, {
            'action': 'associate_commercial_customer',
            '_selected_action': [customer.pk for customer in customers],
            'association_token': review.context['form']['association_token'].value(),
            **fields,
        })

    def test_customers_list_shows_and_filters_commercial_groups(self):
        collective = CommercialCustomer.objects.create(code='AAA', name='Another company')
        CustomerSection.objects.create(commercial_customer=self.commercial, source_customer=self.ccs)
        unlinked = Customer.objects.create(code='ZZZ', name='Unlinked', source_row_number=3)
        response = self.client.get(self.customers_url)
        self.assertContains(response, f'href="{self.change_url}">Example company</a>', count=2)
        self.assertContains(response, f'href="{self.groups_url}"')
        self.assertContains(response, 'Comercial Groups')
        changelist = response.context['cl']
        group_filter = next(spec for spec in changelist.filter_specs if spec.parameter_name == 'commercial_customer')
        self.assertEqual(
            [choice['display'] for choice in group_filter.choices(changelist)],
            ['All', 'Not linked', 'AAA', 'ABC'],
        )
        for params, expected in (
            ({'commercial_customer': self.commercial.pk}, [self.abc, self.ccs]),
            ({'commercial_customer': collective.pk}, []),
            ({'commercial_customer': 'none'}, [unlinked]),
            ({'commercial_customer': self.commercial.pk, 'quoting': 'no'}, [self.abc, self.ccs]),
            ({'commercial_customer': self.commercial.pk, 'quoting': 'yes'}, []),
            ({'q': 'Example company'}, [self.abc, self.ccs]),
        ):
            with self.subTest(params=params):
                results = self.client.get(self.customers_url, params).context['cl'].result_list
                self.assertCountEqual(results, expected)

    def test_group_list_links_to_the_group_form_and_searches_by_code_and_name(self):
        CommercialCustomer.objects.create(code='OTHER', name='Separate group')
        page = self.client.get(self.groups_url)
        self.assertEqual(page.context['title'], 'Comercial Groups')
        self.assertContains(page, f'href="{self.change_url}">Example company</a>')
        self.assertRedirects(self.client.get(self.workspace_url), self.groups_url)
        self.assertEqual(self.client.post(self.workspace_url).status_code, 405)
        for query in ('ABC', 'Example company'):
            with self.subTest(query=query):
                page = self.client.get(self.groups_url, {'q': query})
                self.assertEqual(list(page.context['cl'].result_list), [self.commercial])

    def test_existing_group_form_hides_and_preserves_notes(self):
        self.commercial.notes = 'Existing notes'
        self.commercial.save(update_fields=['notes'])
        edit_url = f'{self.change_url}?from_commercial_group=1'
        page = self.client.get(edit_url)
        self.assertContains(page, f'href="{self.groups_url}">Back to Comercial Groups</a>')
        self.assertContains(page, 'Original account')
        self.assertNotContains(page, 'name="notes"')

        response = self.client.post(edit_url, {
            'code': 'NEWCODE', 'name': 'Renamed company', 'notes': 'Attempted edit', '_save': 'Save',
        })
        self.assertEqual(response.status_code, 302)
        self.commercial.refresh_from_db()
        self.assertEqual(self.commercial.code, 'NEWCODE')
        self.assertEqual(self.commercial.name, 'Renamed company')
        self.assertEqual(self.commercial.notes, 'Existing notes')
        self.assertEqual(self.abc.commercial_section.commercial_customer, self.commercial)

    def test_delete_group_preserves_customers_and_calculator_configuration(self):
        other_group = CommercialCustomer.objects.create(code='OTHER', name='Other group')
        third_customer = Customer.objects.create(code='ZZZ', name='Third account', source_row_number=3)
        other_link = CustomerSection.objects.create(commercial_customer=other_group, source_customer=third_customer)
        CustomerSection.objects.create(commercial_customer=self.commercial, source_customer=self.ccs)
        account = Client.objects.create(code='ABC', name='Freight account', quoting_enabled=True)
        self.abc.linked_client = account
        self.abc.save(update_fields=['linked_client'])
        calculator = FreightCalculator.objects.create(client=account, name='Calculator')
        service = CarrierService.objects.create(carrier=Carrier.objects.create(code='KTI'), service_code='GENERAL')
        assignment = CustomerCarrierProfileAssignment.objects.create(
            customer=self.abc, profile_account=account, carrier_service=service,
        )
        preserved = [self.abc, self.ccs, other_group, other_link, account, calculator, assignment]
        before = [type(obj).objects.values().get(pk=obj.pk) for obj in preserved]
        delete_url = reverse('admin:clients_commercialcustomer_delete_group', args=[self.commercial.pk])

        self.assertContains(self.client.get(self.change_url), f'href="{delete_url}">Delete group</a>')
        confirmation = self.client.get(delete_url)
        self.assertContains(confirmation, '2 linked customers will stay in Customers')
        self.assertTrue(CommercialCustomer.objects.filter(pk=self.commercial.pk).exists())
        self.assertEqual(self.commercial.sections.count(), 2)

        response = self.client.post(delete_url)
        self.assertRedirects(response, self.groups_url)
        self.assertFalse(CommercialCustomer.objects.filter(pk=self.commercial.pk).exists())
        self.assertFalse(CustomerSection.objects.filter(source_customer__in=[self.abc, self.ccs]).exists())
        self.assertEqual([type(obj).objects.values().get(pk=obj.pk) for obj in preserved], before)
        self.assertTrue(LogEntry.objects.filter(object_id=str(self.commercial.pk), action_flag=DELETION).exists())

    def test_staff_without_admin_role_cannot_delete_group(self):
        user = get_user_model().objects.create_user('staff', is_staff=True)
        self.client.force_login(user)
        delete_url = reverse('admin:clients_commercialcustomer_delete_group', args=[self.commercial.pk])

        self.assertEqual(self.client.get(delete_url).status_code, 403)
        self.assertEqual(self.client.post(delete_url).status_code, 403)
        self.assertTrue(CommercialCustomer.objects.filter(pk=self.commercial.pk).exists())

    def test_group_list_can_create_a_group_with_linked_customers(self):
        add_url = reverse('admin:clients_commercialcustomer_add')
        self.assertContains(self.client.get(self.groups_url), f'href="{add_url}"')
        form = self.client.get(add_url)
        self.assertContains(form, 'Add customer codes')
        self.assertNotContains(form, 'name="notes"')
        response = self.client.post(add_url, {
            'code': 'NEW', 'name': 'New group', 'customer_codes_to_add': [self.ccs.pk], '_save': 'Save',
        })
        self.assertEqual(response.status_code, 302)
        group = CommercialCustomer.objects.get(code='NEW')
        self.assertEqual(self.ccs.commercial_section.commercial_customer, group)

    def test_association_button_links_selected_customer(self):
        review = self.client.post(self.customers_url, {
            'open_commercial_association': '1', 'action': 'set_active', '_selected_action': [self.ccs.pk],
        })
        self.assertContains(review, 'Second account')
        self.assertFalse(CustomerSection.objects.filter(source_customer=self.ccs).exists())
        response = self.confirm_association(review, [self.ccs], commercial_customer=self.commercial.pk)
        self.assertRedirects(response, self.customers_url)
        self.assertEqual(self.ccs.commercial_section.commercial_customer, self.commercial)
        self.ccs.refresh_from_db()
        self.assertIsNone(self.ccs.linked_client_id)

    def test_commercial_group_dialog_links_multiple_customers_after_move_confirmation(self):
        url = f'{self.customers_url}?q=account'
        header = {'X-Commercial-Group-Dialog': '1'}
        selected = [self.abc.pk, self.ccs.pk]
        review = self.client.post(url, {
            'open_commercial_association': '1', '_selected_action': selected,
        }, headers=header)
        self.assertEqual(review.headers['X-Commercial-Group-Dialog'], '1')
        self.assertTemplateUsed(review, 'admin/clients/customer/commercial_group_form.html')
        self.assertContains(review, '2 selected customers')
        self.assertContains(review, 'Search groups by code or name')
        self.assertContains(review, 'ABC — Example company')
        post = {
            'action': 'associate_commercial_customer',
            '_selected_action': selected,
            'association_token': review.context['form']['association_token'].value(),
            'new_code': 'NEW',
            'new_name': 'New group',
        }
        needs_confirmation = self.client.post(url, post, headers=header)
        self.assertContains(needs_confirmation, 'Confirm the move to change the current commercial group.')
        self.assertFalse(CommercialCustomer.objects.filter(code='NEW').exists())
        self.assertFalse(CustomerSection.objects.filter(source_customer=self.ccs).exists())
        saved = self.client.post(url, {**post, 'confirm_moves': 'on'}, headers=header)

        self.assertEqual(saved.json(), {'redirect': url})
        self.assertCountEqual(
            CustomerSection.objects.filter(commercial_customer__code='NEW')
            .values_list('source_customer_id', flat=True),
            selected,
        )
        self.assertCountEqual(
            Customer.objects.filter(pk__in=selected).values_list('linked_client_id', flat=True), [None, None],
        )

    def test_move_from_another_group_requires_review_and_preserves_existing_link(self):
        current = CommercialCustomer.objects.create(code='OTHER', name='Other company')
        section = CustomerSection.objects.create(commercial_customer=current, source_customer=self.ccs, notes='Keep')
        review = self.client.post(self.customers_url, {
            'action': 'associate_commercial_customer', 'index': '0', '_selected_action': [self.ccs.pk],
        })
        self.assertContains(review, 'OTHER — Other company')
        response = self.confirm_association(review, [self.ccs], commercial_customer=self.commercial.pk)
        self.assertContains(response, 'Confirm the move to change the current commercial group.')
        section.refresh_from_db()
        self.assertEqual(section.commercial_customer, current)
        response = self.confirm_association(
            review, [self.ccs], commercial_customer=self.commercial.pk, confirm_moves='on',
        )
        self.assertRedirects(response, self.customers_url)
        section.refresh_from_db()
        self.assertEqual(section.commercial_customer, self.commercial)
        self.assertEqual(section.notes, 'Keep')

    def test_create_group_and_review_concurrent_association(self):
        review = self.client.post(self.customers_url, {
            'open_commercial_association': '1', '_selected_action': [self.ccs.pk],
        })
        CustomerSection.objects.create(commercial_customer=self.commercial, source_customer=self.ccs)
        updated_review = self.confirm_association(review, [self.ccs], new_code='NEW', new_name='New Group')
        self.assertContains(updated_review, 'Review the customers and confirm again.')
        self.assertFalse(CommercialCustomer.objects.filter(code='NEW').exists())
        response = self.confirm_association(updated_review, [self.ccs], new_code='NEW', new_name='New Group',
                                            confirm_moves='on')
        self.assertRedirects(response, self.customers_url)
        self.assertEqual(CustomerSection.objects.get(source_customer=self.ccs).commercial_customer.code, 'NEW')

    def test_search_and_save_code_with_commercial_customer(self):
        response = self.client.get(self.change_url)
        self.assertContains(response, 'Original account')
        customer_url = reverse('admin:clients_customer_change', args=[self.abc.pk])
        self.assertContains(response, f'href="{customer_url}">ABC</a>')
        self.assertContains(response, self.search_url)
        self.assertContains(response, 'name="_save"', count=1)
        self.assertNotContains(response, 'name="_continue"')
        self.assertNotContains(response, 'name="_addanother"')

        response = self.client.get(self.search_url, {'term': 'Second account'})
        self.assertEqual(response.json()['results'], [{'id': str(self.ccs.pk), 'text': str(self.ccs)}])

        response = self.client.post(self.change_url, {
            'code': 'ABC', 'name': 'Updated company', 'customer_codes_to_add': [self.ccs.pk],
        })
        self.assertEqual(response.status_code, 302)
        self.commercial.refresh_from_db()
        self.assertEqual(self.commercial.name, 'Updated company')
        self.assertQuerySetEqual(self.commercial.sections.values_list('source_customer__code', flat=True), ['ABC', 'CCS'])
        self.assertContains(self.client.get(self.change_url), 'Second account')

    def test_code_linked_elsewhere_cannot_be_selected_or_saved(self):
        other = CommercialCustomer.objects.create(code='OTHER', name='Other company')
        section = CustomerSection.objects.create(commercial_customer=other, source_customer=self.ccs)

        response = self.client.get(self.search_url, {'term': 'CCS'})
        self.assertEqual(response.json()['results'], [{
            'id': str(self.ccs.pk), 'text': f'{self.ccs} (linked to OTHER)', 'disabled': True,
        }])

        response = self.client.post(self.change_url, {
            'code': 'ABC', 'name': 'Updated company', 'customer_codes_to_add': [self.ccs.pk],
        })
        self.assertContains(response, 'CCS is already linked to OTHER.')
        self.commercial.refresh_from_db()
        self.assertEqual(self.commercial.name, 'Example company')
        self.assertTrue(other.sections.filter(source_customer=self.ccs).exists())

        response = self.client.post(self.change_url, {
            'code': 'ABC', 'name': 'Updated company', 'customer_links_to_remove': [section.pk],
        })
        self.assertContains(response, 'Select a valid choice.')
        self.assertTrue(other.sections.filter(pk=section.pk).exists())

    def test_unlink_code_without_deleting_customer(self):
        section = CustomerSection.objects.create(commercial_customer=self.commercial, source_customer=self.ccs)
        response = self.client.get(self.change_url)
        sidebar_urls = [
            model['admin_url']
            for app in response.context['available_apps']
            for model in app['models']
        ]
        self.assertIn(self.groups_url, sidebar_urls)
        self.assertNotIn(reverse('admin:clients_customersection_changelist'), sidebar_urls)
        self.assertContains(response, 'Tick the codes you want to unlink, then click Save.')
        self.assertContains(response, 'Linked customer codes')
        self.assertContains(response, f'Unlink {self.ccs}')
        self.assertContains(response, 'id="id_customer_links_to_remove"')
        self.assertContains(response, f'name="customer_links_to_remove" value="{section.pk}"')

        section_url = reverse('admin:clients_customersection_change', args=[section.pk])
        response = self.client.get(section_url)
        self.assertContains(response, f'href="{self.change_url}#id_customer_links_to_remove"')
        self.assertContains(response, 'Unlink CCS in ABC')

        response = self.client.post(self.change_url, {
            'code': 'ABC', 'name': 'Example company', 'customer_links_to_remove': [section.pk],
        })
        self.assertEqual(response.status_code, 302)
        self.assertQuerySetEqual(self.commercial.sections.values_list('source_customer__code', flat=True), ['ABC'])
        self.assertTrue(Customer.objects.filter(pk=self.ccs.pk).exists())
        response = self.client.get(self.search_url, {'term': 'CCS'})
        self.assertEqual(response.json()['results'], [{'id': str(self.ccs.pk), 'text': str(self.ccs)}])
        self.assertIn(str(self.ccs), LogEntry.objects.get(object_id=str(self.commercial.pk)).get_change_message())
