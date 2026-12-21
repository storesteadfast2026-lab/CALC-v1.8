from django import forms

from apps.imports.services.product_availability import (
    INCOMPLETE_PHYSICAL_DATA_MESSAGE,
    LARGE_DIMENSION_DIFFERENCE_MESSAGE,
    UNKNOWN_DIMENSIONS_MESSAGE,
)

from .models import InterfaceSettings


PRODUCT_CONTACT = 'Steadfast Contact Center or Customer Service'
DEFAULT_CONTACT = 'Steadfast Customer Service'
MESSAGE_DEFAULTS = {
    'unavailable_route': (
        'Route unavailable',
        'Please contact {contact} for assistance.',
        DEFAULT_CONTACT,
    ),
    'provisional_estimate': (
        'Provisional estimate',
        'Provisional estimates use confirmed charges only. Unresolved charges are not included. '
        'Please contact {contact} if final confirmation is required.',
        DEFAULT_CONTACT,
    ),
    'product_dimensions': (
        'Product dimensions unavailable',
        UNKNOWN_DIMENSIONS_MESSAGE.replace(PRODUCT_CONTACT, '{contact}'),
        PRODUCT_CONTACT,
    ),
    'product_confirmation': (
        'Product dimensions need confirmation',
        LARGE_DIMENSION_DIFFERENCE_MESSAGE.replace(PRODUCT_CONTACT, '{contact}'),
        PRODUCT_CONTACT,
    ),
    'product_weight': (
        'Product weight or volume unavailable',
        INCOMPLETE_PHYSICAL_DATA_MESSAGE.replace(PRODUCT_CONTACT, '{contact}'),
        PRODUCT_CONTACT,
    ),
    'sku_search_label': (
        'Unavailable product label in SKU search',
        'Call {contact}',
        'Steadfast Contact Center / Customer Service',
    ),
}
CONTACT_FIELDS = ('contact_name', 'contact_phone', 'contact_email')
FTP_MESSAGE_FIELDS = ('ftp_report_recipient', 'ftp_report_message')
FTP_REPORT_DEFAULT_MESSAGE = 'Here are the results of the scheduled FTP import.'
PRODUCT_MESSAGE_KEYS = {
    UNKNOWN_DIMENSIONS_MESSAGE: 'product_dimensions',
    LARGE_DIMENSION_DIFFERENCE_MESSAGE: 'product_confirmation',
    INCOMPLETE_PHYSICAL_DATA_MESSAGE: 'product_weight',
}


def current_support_messages():
    saved = InterfaceSettings.objects.filter(pk=1).values_list(
        'customer_service_messages', flat=True,
    ).first() or {}
    details = ' · '.join(saved[key] for key in CONTACT_FIELDS[1:] if saved.get(key))
    rendered = {}
    for key, (_, default_text, default_contact) in MESSAGE_DEFAULTS.items():
        contact = saved.get('contact_name') or default_contact
        if details and key != 'sku_search_label':
            contact = f'{contact} ({details})'
        rendered[key] = (saved.get(key) or default_text).replace('{contact}', contact)
    return rendered


def message_field(key):
    label, default_text, _ = MESSAGE_DEFAULTS[key]
    return forms.CharField(
        label=label, required=False, max_length=500,
        widget=forms.Textarea(attrs={
            'rows': 3,
            'placeholder': default_text,
            'style': 'width: min(100%, 72rem); min-width: 0; box-sizing: border-box;',
        }),
    )


class InterfaceSettingsForm(forms.ModelForm):
    contact_name = forms.CharField(label='Contact name', required=False, max_length=120)
    contact_phone = forms.CharField(label='Contact phone', required=False, max_length=40)
    contact_email = forms.EmailField(label='Contact email', required=False, max_length=254)
    unavailable_route = message_field('unavailable_route')
    provisional_estimate = message_field('provisional_estimate')
    product_dimensions = message_field('product_dimensions')
    product_confirmation = message_field('product_confirmation')
    product_weight = message_field('product_weight')
    sku_search_label = message_field('sku_search_label')
    ftp_report_recipient = forms.EmailField(
        label='Email recipient', required=False, max_length=254,
        help_text='Leave blank to turn off these emails.',
    )
    ftp_report_message = forms.CharField(
        label='Email message', required=False, max_length=2000,
        help_text='The file results are listed after this message.',
        widget=forms.Textarea(attrs={
            'rows': 4,
            'placeholder': FTP_REPORT_DEFAULT_MESSAGE,
            'style': 'width: min(100%, 72rem); min-width: 0; box-sizing: border-box;',
        }),
    )

    class Meta:
        model = InterfaceSettings
        fields = ('enter_moves_to_next_field', 'autosave_enabled', 'autosave_minutes')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        saved = self.instance.customer_service_messages
        for key in (*CONTACT_FIELDS, *MESSAGE_DEFAULTS, *FTP_MESSAGE_FIELDS):
            self.initial.setdefault(key, saved.get(key, ''))

    def save(self, commit=True):
        self.instance.customer_service_messages = {
            key: self.cleaned_data[key]
            for key in (*CONTACT_FIELDS, *MESSAGE_DEFAULTS, *FTP_MESSAGE_FIELDS)
            if self.cleaned_data[key]
        }
        return super().save(commit=commit)
