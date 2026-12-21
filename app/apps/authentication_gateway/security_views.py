from base64 import b64encode
from time import time
from urllib.parse import quote, urlencode
from uuid import uuid4

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.admin import site
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseForbidden
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing

from apps.audit.activity import record_activity
from apps.audit.models import UserActivity

from .login_security import (
    authenticator_secret, configured_authenticator_groups, ip_denial, key_fingerprint, parse_address,
    parse_network, requires_authenticator, setup_key, sign_in_address, verify_authenticator,
)
from .models import LoginAuthenticator, LoginSecurityPolicy
from .password_policy import PASSWORD_GROUPS, PASSWORD_REQUIREMENTS
from .services import CalculatorAccessDenied, get_calculator_profile, is_django_administrator


PENDING_LOGIN = 'pending_two_factor_login'
CHALLENGE_SECONDS = 300
SIGN_IN_RESULTS = {
    'USER_LOGIN': 'Signed in',
    'USER_LOGIN_FAILED': 'Failed',
    'USER_LOGIN_DENIED': 'Denied',
    'USER_LOGIN_IP_BLOCKED': 'Blocked by IP',
}


def _blocked_sign_in(request, reason):
    record_activity(
        request, 'USER_LOGIN_IP_BLOCKED', reason, severity='WARNING',
        require_forwarded_client=True,
    )
    request._audit_auth_event = True
    return HttpResponseForbidden('Sign-in is not permitted from this IP.')


class SecureSignInMixin:
    admin_sign_in = False

    def dispatch(self, request, *args, **kwargs):
        self.policy = LoginSecurityPolicy.current()
        self.sign_in_ip = sign_in_address(request)
        denial = ip_denial(self.policy, self.sign_in_ip)
        if denial:
            return _blocked_sign_in(request, denial)
        if request.method == 'POST':
            request.session.pop(PENDING_LOGIN, None)
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        user = form.get_user()
        if not requires_authenticator(self.policy, user, self.sign_in_ip):
            return super().form_valid(form)
        if self.admin_sign_in and not is_django_administrator(user):
            form.add_error(None, 'You do not have access to Django Administration.')
            return self.form_invalid(form)
        device, _ = LoginAuthenticator.objects.get_or_create(user=user, defaults={
            'nonce': uuid4(),
            'key_fingerprint': key_fingerprint(settings.SECRET_KEY),
        })
        self.request.session.cycle_key()
        self.request.session[PENDING_LOGIN] = {
            'user': str(user.pk),
            'backend': user.backend,
            'auth_hash': user.get_session_auth_hash(),
            'nonce': str(device.nonce),
            'created': int(time()),
            'admin': self.admin_sign_in,
            'next': self.get_success_url(),
            'ip': str(self.sign_in_ip),
        }
        return redirect('verify_login')


class AuthenticatorCodeForm(forms.Form):
    code = forms.RegexField(
        r'\A[0-9]{6}\Z', label='Authenticator code', min_length=6, max_length=6,
        help_text='Enter the six-digit code shown in your authenticator app.',
        widget=forms.TextInput(attrs={'inputmode': 'numeric', 'autocomplete': 'one-time-code', 'autofocus': True}),
    )


def _challenge_user(pending):
    user = get_user_model().objects.filter(pk=pending['user'], is_active=True).first()
    if user is None or not constant_time_compare(user.get_session_auth_hash(), pending['auth_hash']):
        return None
    if pending['admin']:
        return user if user.is_staff and is_django_administrator(user) else None
    try:
        get_calculator_profile(user)
    except CalculatorAccessDenied:
        return None
    return user


def _authenticator_qr(username, key):
    issuer = 'Steadfast Freight'
    label = f"{quote(issuer, safe='')}:{quote(username, safe='')}"
    query = urlencode({'secret': key, 'issuer': issuer}, quote_via=quote)
    drawing = Drawing(192, 192)
    drawing.add(QrCodeWidget(f'otpauth://totp/{label}?{query}', barWidth=192, barHeight=192))
    svg = drawing.asString('svg')
    encoded = b64encode(svg.encode('utf-8')).decode('ascii')
    return f'data:image/svg+xml;base64,{encoded}'


@login_not_required
@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(['GET', 'POST'])
def verify_login(request):
    pending = request.session.get(PENDING_LOGIN)
    login_url = 'admin:login' if pending and pending['admin'] else 'login'
    if not pending or not 0 <= int(time()) - pending['created'] < CHALLENGE_SECONDS:
        request.session.pop(PENDING_LOGIN, None)
        return redirect(login_url)

    policy = LoginSecurityPolicy.current()
    address = sign_in_address(request)
    denial = ip_denial(policy, address)
    if denial or str(address) != pending['ip']:
        request.session.pop(PENDING_LOGIN, None)
        return _blocked_sign_in(request, denial or 'The sign-in IP changed during verification.')
    user = _challenge_user(pending)
    if user is None or not requires_authenticator(policy, user, address):
        request.session.pop(PENDING_LOGIN, None)
        return redirect(login_url)

    device = LoginAuthenticator.objects.filter(user=user, nonce=pending['nonce']).first()
    secret = authenticator_secret(device) if device else None
    if secret is None:
        request.session.pop(PENDING_LOGIN, None)
        return HttpResponseForbidden('Your authenticator is unavailable. Contact your administrator.')

    form = AuthenticatorCodeForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        error = verify_authenticator(device.pk, pending['nonce'], form.cleaned_data['code'])
        if error:
            form.add_error('code', error)
        else:
            request.session.pop(PENDING_LOGIN, None)
            login(request, user, backend=pending['backend'])
            return redirect(pending['next'])

    key = setup_key(secret) if device.last_step == -1 else ''
    if key:
        form.fields['code'].widget.attrs.pop('autofocus', None)
    return render(request, 'registration/verify_login.html', {
        'title': 'Two-step sign-in',
        'site_header': site.site_header,
        'site_title': site.site_title,
        'form': form,
        'setup_key': key,
        'setup_qr': _authenticator_qr(user.get_username(), key) if key else '',
        'login_url': reverse(login_url),
    })


class LoginSecurityForm(forms.ModelForm):
    test_ip = forms.CharField(label='IP address to test', required=False, widget=forms.TextInput(attrs={'maxlength': 80}))
    authenticator_groups = forms.MultipleChoiceField(
        label='Require an authenticator for these groups',
        choices=[(group, group) for _, group in PASSWORD_GROUPS],
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = LoginSecurityPolicy
        fields = ('ip_mode', 'allowlist', 'blocklist')
        labels = {
            'ip_mode': 'IP access mode',
            'allowlist': 'Allowlist',
            'blocklist': 'Blocklist',
        }
        widgets = {
            'allowlist': forms.Textarea(attrs={'rows': 5, 'cols': 38}),
            'blocklist': forms.Textarea(attrs={'rows': 5, 'cols': 38}),
        }

    def __init__(self, *args, preview=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.preview = preview
        self.initial['authenticator_groups'] = configured_authenticator_groups(self.instance)
        self.password_rows = []
        self.password_columns = [label for _, label in PASSWORD_REQUIREMENTS]
        for slug, group in PASSWORD_GROUPS:
            requirements = self.instance.password_requirements.get(group, {})
            fields = []
            for key, label in PASSWORD_REQUIREMENTS:
                name = f'password_{slug}_{key}'
                self.fields[name] = forms.IntegerField(
                    label=f'{group} {label.lower()}', min_value=0, required=False,
                    initial=requirements.get(key, 0),
                    widget=forms.NumberInput(attrs={
                        'style': 'width: 6em', 'aria-label': f'{group} {label.lower()}',
                    }),
                )
                fields.append(self[name])
            self.password_rows.append((group, fields))

    @property
    def password_table_rows(self):
        return [
            (group, fields, authenticator)
            for (group, fields), authenticator in zip(self.password_rows, self['authenticator_groups'], strict=True)
        ]

    def save(self, commit=True):
        self.instance.authenticator_groups = self.cleaned_data['authenticator_groups']
        requirements = {}
        for group, fields in self.password_rows:
            previous = self.instance.password_requirements.get(group, {})
            requirements[group] = {
                key: (self.cleaned_data[field.name] or 0) if field.html_name in self.data else previous.get(key, 0)
                for (key, _), field in zip(PASSWORD_REQUIREMENTS, fields)
            }
        self.instance.password_requirements = requirements
        return super().save(commit=commit)

    def clean_test_ip(self):
        if not self.preview:
            return None
        try:
            return parse_address(self.cleaned_data['test_ip'])
        except ValueError as exc:
            raise forms.ValidationError('Enter a valid IPv4 or IPv6 address.') from exc

    def _clean_networks(self, field):
        value = self.cleaned_data[field]
        if len(value) > 8192:
            raise forms.ValidationError('Keep the list under 8192 characters.')
        networks = {}
        for number, line in enumerate(value.splitlines(), 1):
            if line.strip():
                try:
                    networks[str(parse_network(line.strip()))] = None
                except ValueError as exc:
                    raise forms.ValidationError(f'Line {number} must contain an IP address or CIDR range.') from exc
        return '\n'.join(networks)

    def clean_allowlist(self):
        return self._clean_networks('allowlist')

    def clean_blocklist(self):
        return self._clean_networks('blocklist')

    def clean(self):
        data = super().clean()
        if data.get('ip_mode') == LoginSecurityPolicy.IPMode.ALLOWLIST and not data.get('allowlist') and 'allowlist' not in self.errors:
            self.add_error('allowlist', 'Add an IP address or range for allowlist-only mode.')
        return data


@require_http_methods(['GET', 'POST'])
def login_security_settings(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    preview = request.method == 'POST' and 'test' in request.POST
    form = LoginSecurityForm(
        request.POST if request.method == 'POST' else None,
        instance=LoginSecurityPolicy.current(), preview=preview,
    )
    address = sign_in_address(request)
    result = None
    if request.method == 'POST' and form.is_valid():
        if preview:
            target = form.cleaned_data['test_ip']
            result = (target, ip_denial(form.instance, target))
        elif ip_denial(form.instance, address):
            form.add_error(None, 'These settings would block your current sign-in IP. Update the lists before saving.')
        else:
            form.save()
            messages.success(request, 'Login & Security settings saved.')
            return redirect('admin:login_security')
    recent_sign_ins = []
    events = UserActivity.objects.filter(event_type__in=SIGN_IN_RESULTS).select_related('actor')
    for event in events.order_by('-created_at', '-pk')[:10]:
        metadata = event.metadata if isinstance(event.metadata, dict) else {}
        username = metadata.get('username') or metadata.get('attempted_username')
        recent_sign_ins.append({
            'created_at': event.created_at,
            'username': username or (event.actor.get_username() if event.actor else ''),
            'ip_address': event.ip_address,
            'result': SIGN_IN_RESULTS[event.event_type],
        })
    return render(request, 'admin/login_security.html', {
        **site.each_context(request),
        'title': 'Login & Security',
        'form': form,
        'current_ip': address,
        'result': result,
        'recent_sign_ins': recent_sign_ins,
    })

