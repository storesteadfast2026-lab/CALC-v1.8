"""Autosave uses the existing Admin validation, permissions and audit path."""

import hashlib
import json
from urllib.parse import urlsplit

from django.core import signing
from django.db import transaction
from django.http import JsonResponse
from django.utils.deprecation import MiddlewareMixin

from .models import InterfaceSettings


def interface_preferences():
    # Defaults also allow read-only pages to render before migrations are applied.
    from django.db.utils import OperationalError, ProgrammingError
    try:
        config = InterfaceSettings.objects.filter(pk=1).first()
    except (OperationalError, ProgrammingError):
        config = None
    return {
        'enter_moves_to_next_field': config.enter_moves_to_next_field if config else True,
        'enabled': config.autosave_enabled if config else True,
        'minutes': config.autosave_minutes if config else 5,
    }


def fingerprint(model_admin, request, obj):
    def record(instance):
        return [str(getattr(instance, field.attname)) for field in instance._meta.concrete_fields]

    state = [record(obj)]
    for field in obj._meta.many_to_many:
        state.append(sorted(str(pk) for pk in getattr(obj, field.name).values_list('pk', flat=True)))
    for inline in model_admin.get_inline_instances(request, obj):
        fk = inline.get_formset(request, obj).fk
        state.append([record(row) for row in inline.get_queryset(request).filter(
            **{fk.name: obj}
        ).order_by('pk')])
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def snapshot(model_admin, request, obj):
    return signing.dumps({
        'model': obj._meta.label_lower, 'pk': str(obj.pk),
        'state': fingerprint(model_admin, request, obj),
    }, salt='admin-autosave')


class AdminInterfaceMiddleware(MiddlewareMixin):
    def __call__(self, request):
        if request.headers.get('X-Admin-Autosave') == '1':
            with transaction.atomic():
                return super().__call__(request)
        return super().__call__(request)

    @staticmethod
    def eligible(request, view_func):
        match = request.resolver_match
        model_admin = getattr(view_func, 'model_admin', None)
        if not model_admin or not match or match.namespace != 'admin':
            return None
        opts = model_admin.model._meta
        if match.url_name != f'{opts.app_label}_{opts.model_name}_change':
            return None
        # Credentials, permissions and this timer require an explicit Save.
        if opts.app_label in {'auth', 'authentication_gateway'}:
            return None
        return model_admin

    def process_view(self, request, view_func, view_args, view_kwargs):
        model_admin = self.eligible(request, view_func)
        request.admin_interface_model = model_admin
        if request.headers.get('X-Admin-Autosave') != '1':
            return None
        # The carrier editor already has its own locked row snapshot and validation.
        match = request.resolver_match
        if (match and match.namespace == 'admin' and match.url_name == 'carriers_carrier_changelist'
                and request.method == 'POST' and request.user.is_authenticated):
            if not interface_preferences()['enabled']:
                return JsonResponse({'error': 'Automatic save is disabled.'}, status=409)
            return None
        if request.method != 'POST' or not model_admin or not request.user.is_authenticated:
            return JsonResponse({'error': 'Automatic save is unavailable here.'}, status=400)
        if not interface_preferences()['enabled']:
            return JsonResponse({'error': 'Automatic save is disabled.'}, status=409)
        try:
            token = signing.loads(request.POST.get('_autosave_snapshot', ''),
                                  salt='admin-autosave', max_age=86400)
        except signing.BadSignature:
            return JsonResponse({'error': 'Reload before saving automatically.'}, status=409)
        obj = model_admin.model.objects.select_for_update().filter(
            pk=view_kwargs.get('object_id')
        ).first()
        if obj is None or not model_admin.has_change_permission(request, obj):
            return JsonResponse({'error': 'Permission denied.'}, status=403)
        if token != {'model': obj._meta.label_lower, 'pk': str(obj.pk),
                     'state': fingerprint(model_admin, request, obj)}:
            return JsonResponse({'error': 'Record changed elsewhere. Reload and review before saving.'}, status=409)
        if request.FILES or any(key.endswith('-DELETE') and value for key, value in request.POST.items()):
            return JsonResponse({'error': 'Save files and deletions manually.'}, status=400)
        # Ignore action buttons: only the normal change form may run.
        allowed = {name for name in model_admin.get_form(request, obj).base_fields}
        prefixes = []
        for formset, _ in model_admin.get_formsets_with_inlines(request, obj):
            prefix = formset.get_default_prefix()
            bound = formset(request.POST, request.FILES, instance=obj, prefix=prefix)
            if any(form.has_changed() for form in bound.extra_forms):
                return JsonResponse({'error': 'Save new related records manually.'}, status=400)
            prefixes.append(prefix + '-')
        prefixes = tuple(prefixes)
        data = request.POST.copy()
        for key in list(data):
            if key not in allowed and key not in {'csrfmiddlewaretoken', '_autosave_snapshot'} and not key.startswith(prefixes):
                del data[key]
        data['_continue'] = '1'
        request.POST = data
        request.admin_autosave_object = obj

    def process_template_response(self, request, response):
        context = response.context_data
        model_admin = getattr(request, 'admin_interface_model', None)
        obj = (context or {}).get('original')
        if model_admin and obj and model_admin.has_change_permission(request, obj):
            context['admin_autosave_snapshot'] = snapshot(model_admin, request, obj)
        return response

    def process_response(self, request, response):
        obj = getattr(request, 'admin_autosave_object', None)
        if obj is None:
            return response
        if response.status_code == 302 and urlsplit(response['Location']).path == request.path:
            obj.refresh_from_db()
            return JsonResponse({'saved': True, 'snapshot': snapshot(
                request.admin_interface_model, request, obj,
            )})
        # Validation remains owned by Django; do not claim that an invalid form saved.
        return JsonResponse({'error': 'Not saved. Use Save to review validation errors.'}, status=422)
