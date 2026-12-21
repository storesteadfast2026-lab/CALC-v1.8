from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('locations', '0002_shared_from_addresses')]

    operations = [
        migrations.AlterModelOptions(
            name='fromaddress',
            options={'ordering': ['name', 'pk'], 'verbose_name_plural': 'from addresses'},
        ),
    ]
