from django.db import migrations


def seed_carrier_profile_assignments(apps, schema_editor):
    Customer = apps.get_model('clients', 'Customer')
    Profile = apps.get_model('carriers', 'ClientCarrierConfig')
    Assignment = apps.get_model('clients', 'CustomerCarrierProfileAssignment')
    database = schema_editor.connection.alias

    customers_by_account = dict(
        Customer.objects.using(database)
        .filter(is_special=False, linked_client__isnull=False)
        .exclude(code='*')
        .values_list('linked_client_id', 'pk')
    )
    profiles = Profile.objects.using(database).filter(
        active=True, client_id__in=customers_by_account,
    ).values_list('client_id', 'carrier_service_id')
    Assignment.objects.using(database).bulk_create(
        (
            Assignment(
                customer_id=customers_by_account[account_id],
                profile_account_id=account_id,
                carrier_service_id=service_id,
            )
            for account_id, service_id in profiles
        ),
        ignore_conflicts=True,
    )


class Migration(migrations.Migration):
    dependencies = [('clients', '0012_customer_carrier_profile_assignment')]

    operations = [
        migrations.RunPython(seed_carrier_profile_assignments, migrations.RunPython.noop),
    ]
