from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [('audit', '0004_remove_alertdelivery')]

    operations = [
        migrations.AlterModelOptions(
            name='auditevent',
            options={
                'ordering': ['-created_at'],
                'verbose_name': 'System audit event',
                'verbose_name_plural': 'System audit',
            },
        ),
        migrations.CreateModel(
            name='UserActivity',
            fields=[],
            options={
                'proxy': True,
                'default_permissions': (),
                'verbose_name': 'User activity event',
                'verbose_name_plural': 'User activity',
                'indexes': [],
                'constraints': [],
            },
            bases=('audit.auditevent',),
        ),
    ]
