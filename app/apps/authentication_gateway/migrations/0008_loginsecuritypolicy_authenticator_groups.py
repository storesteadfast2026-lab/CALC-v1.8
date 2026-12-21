from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('authentication_gateway', '0007_interfacesettings_customer_service_messages'),
    ]

    operations = [
        migrations.AddField(
            model_name='loginsecuritypolicy',
            name='authenticator_groups',
            field=models.JSONField(blank=True, null=True),
        ),
    ]
