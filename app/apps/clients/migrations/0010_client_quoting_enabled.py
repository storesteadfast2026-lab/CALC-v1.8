from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('clients', '0009_dimension_fallback_default')]

    operations = [
        migrations.AddField(
            model_name='client',
            name='quoting_enabled',
            field=models.BooleanField(default=None, editable=False, null=True),
        ),
    ]
