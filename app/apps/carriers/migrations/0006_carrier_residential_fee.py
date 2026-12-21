from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import migrations, models


def set_tfmx_residential_fee(apps, schema_editor):
    carrier = apps.get_model('carriers', 'Carrier')
    carrier.objects.using(schema_editor.connection.alias).filter(code__iexact='TFMX').update(
        residential_fee=Decimal('30.00'),
    )


class Migration(migrations.Migration):
    dependencies = [('carriers', '0005_dimension_fallback_default')]

    operations = [
        migrations.AddField(
            model_name='carrier',
            name='residential_fee',
            field=models.DecimalField(
                max_digits=9,
                decimal_places=2,
                default=Decimal('0.00'),
                validators=[MinValueValidator(Decimal('0.00'))],
                help_text='Fixed amount added to residential quotes, excluding GST.',
            ),
        ),
        migrations.RunPython(set_tfmx_residential_fee, migrations.RunPython.noop),
    ]
