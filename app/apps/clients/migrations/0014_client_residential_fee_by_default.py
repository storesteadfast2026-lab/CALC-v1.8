from django.db import migrations, models


def enable_bab_residential_fee(apps, schema_editor):
    client = apps.get_model('clients', 'Client')
    client.objects.using(schema_editor.connection.alias).filter(code__iexact='BAB').update(
        residential_fee_by_default=True,
    )


class Migration(migrations.Migration):
    dependencies = [('clients', '0013_seed_carrier_profile_assignments')]

    operations = [
        migrations.AddField(
            model_name='client',
            name='residential_fee_by_default',
            field=models.BooleanField(
                'Residential fee by default',
                default=False,
                help_text='Preselect the residential fee on new quotes for this customer.',
            ),
        ),
        migrations.RunPython(enable_bab_residential_fee, migrations.RunPython.noop),
    ]
