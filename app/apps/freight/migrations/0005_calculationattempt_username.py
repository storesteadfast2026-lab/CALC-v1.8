from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('freight', '0004_calculationattempt_trace'),
    ]

    operations = [
        migrations.AddField(
            model_name='calculationattempt',
            name='username',
            field=models.CharField(blank=True, default='', max_length=150),
            preserve_default=False,
        ),
    ]
