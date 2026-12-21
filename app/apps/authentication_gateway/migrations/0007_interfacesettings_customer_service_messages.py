from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('authentication_gateway', '0006_administrator_quote_history'),
    ]

    operations = [
        migrations.AddField(
            model_name='interfacesettings',
            name='customer_service_messages',
            field=models.JSONField(blank=True, default=dict, editable=False),
        ),
    ]
