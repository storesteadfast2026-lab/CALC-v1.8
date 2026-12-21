from functools import wraps

from django.contrib.admin import AdminSite, ModelAdmin
from django.contrib.admin.apps import AdminConfig
from django.contrib.admin.options import IS_POPUP_VAR
from django.contrib.auth import REDIRECT_FIELD_NAME
from django.contrib.auth.decorators import login_not_required
from django.http import HttpResponseRedirect
from django.urls import path, reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.utils.encoding import iri_to_uri


class CalculatorAdminSite(AdminSite):
    index_template = 'admin/calculator_index.html'

    def get_urls(self):
        from .security_views import login_security_settings

        return [
            path('auth/user/login-security/', self.admin_view(login_security_settings), name='login_security'),
        ] + super().get_urls()

    @method_decorator(never_cache)
    @login_not_required
    def login(self, request, extra_context=None):
        from django.contrib.admin.forms import AdminAuthenticationForm
        from django.contrib.auth.views import LoginView

        from .security_views import SecureSignInMixin

        index_url = reverse('admin:index', current_app=self.name)
        if request.method == 'GET' and self.has_permission(request):
            return HttpResponseRedirect(index_url)

        context = {
            **self.each_context(request),
            'title': _('Log in'),
            'subtitle': None,
            'app_path': request.get_full_path(),
            'username': request.user.get_username(),
        }
        if REDIRECT_FIELD_NAME not in request.GET and REDIRECT_FIELD_NAME not in request.POST:
            context[REDIRECT_FIELD_NAME] = index_url
        context.update(extra_context or {})

        class AdminLoginView(SecureSignInMixin, LoginView):
            admin_sign_in = True

        request.current_app = self.name
        return AdminLoginView.as_view(
            extra_context=context,
            authentication_form=self.login_form or AdminAuthenticationForm,
            template_name=self.login_template or 'admin/login.html',
            next_page=index_url,
        )(request)

    def admin_view(self, view, cacheable=False):
        model_admin = getattr(view, '__self__', None)
        if not isinstance(model_admin, ModelAdmin) or view not in (model_admin.add_view, model_admin.change_view):
            return super().admin_view(view, cacheable)

        @wraps(view)
        def stay_on_save(request, *args, **kwargs):
            if request.method == 'POST' and '_save' in request.POST and not any(
                action in request.POST for action in (IS_POPUP_VAR, '_continue', '_addanother', '_saveasnew')
            ) and (view == model_admin.change_view or model_admin.has_view_or_change_permission(request)):
                # Use Django's save-and-continue response, including its message and URL parameters.
                data = request.POST.copy()
                data['_continue'] = data.pop('_save')[0]
                request.POST = data
            return view(request, *args, **kwargs)

        return super().admin_view(stay_on_save, cacheable)

    def each_context(self, request):
        context = super().each_context(request)
        apps = {app['app_label']: app for app in context['available_apps']}
        settings_models = []
        for label in ('auth', 'authentication_gateway'):
            app = apps.pop(label, None)
            if app:
                settings_models.extend(app['models'])
        settings_order = {
            name: position for position, name in enumerate(
                ('User', 'Group', 'LoginSecurityPolicy')
            )
        }
        settings_models.sort(key=lambda model: settings_order.get(model['object_name'], len(settings_order)))
        current_path = iri_to_uri(request.path)
        menu_urls = (model['admin_url'] for app in context['available_apps'] for model in app['models'])
        current_menu_url = max(
            (url for url in menu_urls if url and current_path.startswith(url)), key=len, default=None,
        )
        route = request.resolver_match
        if route and route.url_name in (
            'carriers_clientcarrierconfig_add',
            'carriers_clientcarrierconfig_change',
            'carriers_clientcarrierconfig_service',
        ):
            carrier_models = apps.get('carriers', {}).get('models', ())
            carrier_menu = next((model for model in carrier_models if model['object_name'] == 'Carrier'), None)
            if carrier_menu and carrier_menu['admin_url']:
                current_menu_url = carrier_menu['admin_url']
        account_models = [
            model for model in settings_models
            if model['object_name'] in ('User', 'Group') and model['admin_url']
        ]
        if account_models:
            account_menu = {**account_models[0], 'name': 'Users & Groups'}
            settings_models = [model for model in settings_models if model not in account_models]
            settings_models.insert(0, account_menu)
            if any(model['admin_url'] == current_menu_url for model in account_models):
                current_menu_url = account_menu['admin_url']
        context.update(
            sidebar_apps=list(apps.values()),
            sidebar_settings_models=settings_models,
            current_menu_url=current_menu_url,
        )
        return context

    def get_app_list(self, request, app_label=None):
        from django.apps import apps

        app_list = super().get_app_list(request)
        for app in app_list:
            if app['app_label'] == 'auth' and request.user.is_superuser:
                app['models'].append({
                    'name': 'Login & Security',
                    'object_name': 'LoginSecurityPolicy',
                    'admin_url': reverse('admin:login_security', current_app=self.name),
                    'perms': {'view': True, 'change': True},
                    'view_only': False,
                })
            if app['app_label'] == 'clients':
                from apps.clients.carrier_profile_assignments import ASSIGNMENT_PAGES

                customer_admin = self.get_model_admin(apps.get_model('clients', 'Customer'))
                if customer_admin.has_view_permission(request):
                    app['models'].extend({
                        'name': page.title,
                        'object_name': page.object_name,
                        'admin_url': reverse(f'admin:{page.url_name}', current_app=self.name),
                        'perms': {'view': True},
                        'view_only': True,
                    } for page in ASSIGNMENT_PAGES if not page.by_customer)
                    if customer_admin.has_manage_commercial_customer_permission(request):
                        app['models'].append({
                            'name': 'Comercial Groups',
                            'object_name': 'CustomerCommercialGroup',
                            'admin_url': reverse('admin:clients_commercialcustomer_changelist', current_app=self.name),
                            'perms': {'view': True, 'change': True},
                            'view_only': False,
                        })
            if app['app_label'] == 'locations':
                for model in app['models']:
                    if model['object_name'] == 'FromAddress' and model['perms']['change']:
                        model['name'] = 'From Addresses'
                        model['admin_url'] = reverse(
                            'admin:locations_fromaddress_bulk_assignments', current_app=self.name,
                        )
                        break
            if app['app_label'] == 'carriers':
                settings = next((model for model in app['models']
                                 if model['object_name'] == 'CarrierGeneralSettings'), None)
                if settings:
                    settings['name'] = 'Carriers General Settings'
                    settings['admin_url'] = reverse(
                        'admin:carriers_carriergeneralsettings_change', args=(1,), current_app=self.name,
                    )
            if app['app_label'] == 'authentication_gateway':
                for model in app['models']:
                    if model['object_name'] == 'InterfaceSettings':
                        model['admin_url'] = reverse(
                            'admin:authentication_gateway_interfacesettings_change',
                            args=(1,), current_app=self.name,
                        )
        apps_by_label = {app['app_label']: app for app in app_list}
        for source_label, model_name, target_label in (
            ('rates', 'FreightZone', 'locations'),
            ('freight', 'CalculationAttempt', 'audit'),
        ):
            source = apps_by_label.get(source_label)
            if source is None:
                continue
            model = next((item for item in source['models'] if item['object_name'] == model_name), None)
            if model is None:
                continue
            source['models'].remove(model)
            target = apps_by_label.get(target_label)
            if target is None:
                target = {
                    'name': apps.get_app_config(target_label).verbose_name,
                    'app_label': target_label,
                    'app_url': reverse('admin:app_list', kwargs={'app_label': target_label}, current_app=self.name),
                    'has_module_perms': True,
                    'models': [],
                }
                app_list.append(target)
                apps_by_label[target_label] = target
            target['models'].append(model)
            target['models'].sort(key=lambda item: item['name'])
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
