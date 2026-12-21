from django.db import migrations


def grant_quote_history_view_permissions(apps, schema_editor):
    database = schema_editor.connection.alias
    groups = apps.get_model('auth', 'Group').objects.using(database)
    administrators = groups.filter(name='Administrators').first()
    if administrators is None:
        return

    content_types = apps.get_model('contenttypes', 'ContentType').objects.using(database)
    permissions = apps.get_model('auth', 'Permission').objects.using(database)
    for app_label, model_name in (('freight', 'CalculationAttempt'), ('saved_estimates', 'SavedEstimate')):
        opts = apps.get_model(app_label, model_name)._meta
        content_type, _ = content_types.get_or_create(app_label=opts.app_label, model=opts.model_name)
        permission, _ = permissions.get_or_create(
            content_type=content_type,
            codename=f'view_{opts.model_name}',
            defaults={'name': f'Can view {opts.verbose_name}'},
        )
        administrators.permissions.add(permission)


class Migration(migrations.Migration):
    dependencies = [
        ('authentication_gateway', '0005_loginsecuritypolicy_password_requirements'),
        ('freight', '0005_calculationattempt_username'),
        ('saved_estimates', '0003_savedestimate_validity'),
    ]

    operations = [migrations.RunPython(grant_quote_history_view_permissions, migrations.RunPython.noop)]
