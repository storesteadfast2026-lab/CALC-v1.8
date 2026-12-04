from django.contrib.admin import AdminSite
from django.contrib.admin.apps import AdminConfig
from django.urls import reverse


class CalculatorAdminSite(AdminSite):
    def get_app_list(self, request, app_label=None):
        from django.apps import apps

        app_list = super().get_app_list(request)
        for app in app_list:
            if app['app_label'] == 'authentication_gateway':
                for model in app['models']:
                    if model['object_name'] == 'InterfaceSettings':
                        model['admin_url'] = reverse(
                            'admin:authentication_gateway_interfacesettings_change',
                            args=(1,), current_app=self.name,
                        )
        rates = next((app for app in app_list if app['app_label'] == 'rates'), None)
        zones = next((model for model in rates['models'] if model['object_name'] == 'FreightZone'), None) if rates else None
        if zones:
            rates['models'].remove(zones)
            locations = next((app for app in app_list if app['app_label'] == 'locations'), None)
            if locations is None:
                locations = {
                    'name': apps.get_app_config('locations').verbose_name,
                    'app_label': 'locations',
                    'app_url': reverse('admin:app_list', kwargs={'app_label': 'locations'}, current_app=self.name),
                    'has_module_perms': True,
                    'models': [],
                }
                app_list.append(locations)
            locations['models'].append(zones)
            locations['models'].sort(key=lambda model: model['name'])
        app_list = [app for app in app_list if app['models']]
        app_list.sort(key=lambda app: app['name'].lower())
        return [app for app in app_list if app['app_label'] == app_label] if app_label else app_list

    def password_change(self, request, extra_context=None):
        from django.contrib.auth.views import PasswordChangeView
        from .credentials import UppercaseOwnPasswordChangeForm
        request.current_app = self.name
        return PasswordChangeView.as_view(
            form_class=UppercaseOwnPasswordChangeForm,
            success_url=reverse('admin:password_change_done', current_app=self.name),
            template_name=self.password_change_template or 'registration/password_change_form.html',
            extra_context={**self.each_context(request), **(extra_context or {})},
        )(request)


class CalculatorAdminConfig(AdminConfig):
    default_site = 'apps.authentication_gateway.admin_site.CalculatorAdminSite'
