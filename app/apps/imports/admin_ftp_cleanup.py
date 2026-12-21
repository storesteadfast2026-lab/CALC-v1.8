import hashlib
import json

from django import forms
from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.clients.models import Client
from apps.imports.services.audit import create_audit_event
from apps.imports.services.xlsx_reader import normalize_product_sku
from apps.products.models import Product, ProductKitComponent


CONFIRMATION_SALT = 'imports.ftp.product-cleanup'


class ProductCleanupForm(forms.Form):
    client = forms.ModelChoiceField(
        label='Customer',
        queryset=Client.objects.filter(
            Exists(Product.objects.filter(client_id=OuterRef('pk'))),
        ).order_by('code'),
    )
    confirmation = forms.CharField(required=False, strip=False)
    preview_token = forms.CharField(required=False, widget=forms.HiddenInput)


def _digest(rows):
    return hashlib.sha256(json.dumps(rows, cls=DjangoJSONEncoder, sort_keys=True).encode()).hexdigest()


def _product_state(client, actor, *, lock=False):
    products = Product.objects.filter(client=client).order_by('pk')
    if lock:
        products = products.select_for_update()
    rows = list(products.values())
    skus = {normalize_product_sku(row['sku']) for row in rows}
    kit_count = sum(
        normalize_product_sku(parent) in skus or normalize_product_sku(component) in skus
        for parent, component in ProductKitComponent.objects.filter(client=client)
        .values_list('parent_sku', 'component_sku')
        .iterator()
    )
    preview = {
        'count': len(rows),
        'active_count': sum(row['active'] for row in rows),
        'sample': sorted(row['sku'] for row in rows)[:12],
        'kit_count': kit_count,
        'phrase': f'DELETE {client.code}',
    }
    if not rows:
        preview['error'] = 'This customer has no Products to remove.'
        return preview
    if len(skus) != len(rows) or '' in skus:
        preview['error'] = 'The current catalogue has duplicate or invalid SKUs. Review them before cleanup.'
        return preview
    if not kit_count:
        preview['state'] = {
            'actor': actor.pk,
            'client': client.pk,
            'products': _digest(rows),
        }
    return preview


@require_http_methods(['GET', 'POST'])
def ftp_cleanup_view(request, admin_site):
    if not request.user.is_superuser:
        raise PermissionDenied

    form = ProductCleanupForm(request.POST if request.method == 'POST' else None)
    preview = None
    if request.method == 'POST' and form.is_valid():
        client = form.cleaned_data['client']
        if request.POST.get('action') == 'delete':
            try:
                expected = signing.loads(
                    form.cleaned_data['preview_token'],
                    salt=CONFIRMATION_SALT,
                    max_age=900,
                )
                with transaction.atomic():
                    client = Client.objects.select_for_update().get(pk=client.pk)
                    preview = _product_state(client, request.user, lock=True)
                    if 'state' not in preview:
                        raise ValueError('Cleanup is blocked. Review the preview below.')
                    if preview['state'] != expected:
                        raise ValueError('The customer or catalogue changed. Preview the cleanup again.')
                    if form.cleaned_data['confirmation'] != preview['phrase']:
                        raise ValueError('Enter the confirmation exactly as shown.')

                    count, deleted = Product.objects.filter(client=client).delete()
                    if count != preview['count'] or deleted != {Product._meta.label: count}:
                        raise ValueError('The cleanup would affect additional records. No products were deleted.')
                    create_audit_event(
                        event_type='IMPORT_FTP_CUSTOMER_PRODUCTS_CLEANED',
                        message=f'{count} operational products deleted for {client.code}.',
                        actor=request.user,
                        client=client,
                        severity='WARNING',
                        metadata={'product_count': count},
                        request=request,
                    )
            except signing.BadSignature:
                form.add_error(None, 'The preview expired or is invalid. Preview the cleanup again.')
            except Client.DoesNotExist:
                form.add_error('client', 'This customer no longer exists.')
            except ValueError as error:
                form.add_error(None, str(error))
            else:
                messages.success(
                    request,
                    f'{count} products removed for {client.code}. You can now upload the new catalogue via FTP.',
                )
                return redirect('admin:imports_ftpimportschedule_cleanup')
        elif request.POST.get('action') == 'preview':
            preview = _product_state(client, request.user)
            if 'state' in preview:
                preview['token'] = signing.dumps(preview['state'], salt=CONFIRMATION_SALT)
        else:
            form.add_error(None, 'Choose Preview cleanup to continue.')

    return TemplateResponse(request, 'admin/imports/ftpimportschedule/cleanup.html', {
        **admin_site.each_context(request),
        'title': 'Master Data Cleanup',
        'form': form,
        'preview': preview,
    })
