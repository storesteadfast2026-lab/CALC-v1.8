"""IP policy and authenticator verification for interactive Django sign-in."""

import base64
import hashlib
import hmac
import time
from datetime import timedelta
from ipaddress import IPv6Address, ip_address, ip_network

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.audit.request_context import get_request_ip

from .models import CalculatorUserProfile, LoginAuthenticator, LoginSecurityPolicy
from .password_policy import PASSWORD_GROUPS, SUPER_USER_POLICY_GROUP
from .services import CUSTOMERS_GROUP, PRIMARY_ACCESS_GROUPS, STEADFAST_USERS_GROUP


def parse_address(value):
    address = ip_address(value)
    if isinstance(address, IPv6Address):
        if address.scope_id is not None:
            raise ValueError('Scoped addresses are not supported.')
        return address.ipv4_mapped or address
    return address


def parse_network(value):
    if '/' not in value:
        value = str(parse_address(value))
    network = ip_network(value)
    if network.version == 6 and network.network_address.ipv4_mapped and network.prefixlen >= 96:
        return ip_network((network.network_address.ipv4_mapped, network.prefixlen - 96))
    return network


def sign_in_address(request):
    try:
        return parse_address(get_request_ip(request, require_forwarded_client=True))
    except ValueError:
        return None


def ip_is_allowlisted(policy, address):
    return address is not None and any(
        address in parse_network(line) for line in policy.allowlist.splitlines()
    )


def ip_denial(policy, address):
    if address is None and (policy.blocklist or policy.ip_mode == LoginSecurityPolicy.IPMode.ALLOWLIST):
        return 'The sign-in IP could not be determined.'
    if address is not None and any(address in parse_network(line) for line in policy.blocklist.splitlines()):
        return 'This IP is on the blocklist.'
    if policy.ip_mode == LoginSecurityPolicy.IPMode.ALLOWLIST and not ip_is_allowlisted(policy, address):
        return 'This IP is missing from the allowlist.'
    return None


def configured_authenticator_groups(policy):
    if policy.authenticator_groups is not None:
        return policy.authenticator_groups
    return [group for _, group in PASSWORD_GROUPS] if policy.two_factor_enabled else []


def requires_authenticator(policy, user, address):
    groups = configured_authenticator_groups(policy)
    if not groups or ip_is_allowlisted(policy, address):
        return False
    if user.is_superuser:
        return SUPER_USER_POLICY_GROUP in groups
    memberships = set(user.groups.filter(name__in=PRIMARY_ACCESS_GROUPS).values_list('name', flat=True))
    if memberships:
        return not memberships.isdisjoint(groups)
    # Older calculator accounts can have a role profile without a Django group.
    if policy.authenticator_groups is None:
        return policy.two_factor_enabled
    profile = getattr(user, 'calculator_profile', None)
    if profile and profile.role == CalculatorUserProfile.Role.CUSTOMER_USER:
        return CUSTOMERS_GROUP in groups
    return bool(
        profile and profile.role == CalculatorUserProfile.Role.INTERNAL_USER and STEADFAST_USERS_GROUP in groups
    )


def key_fingerprint(key):
    return hmac.new(key.encode(), b'login-authenticator-key-id', hashlib.sha256).hexdigest()


def authenticator_secret(device):
    for key in (settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS):
        if hmac.compare_digest(device.key_fingerprint, key_fingerprint(key)):
            return hmac.new(
                key.encode(), b'login-authenticator:' + device.nonce.bytes, hashlib.sha256,
            ).digest()[:20]
    return None


def setup_key(secret):
    return base64.b32encode(secret).decode('ascii')


def totp_code(secret, step):
    digest = hmac.new(secret, step.to_bytes(8, 'big'), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f'{(int.from_bytes(digest[offset:offset + 4], "big") & 0x7fffffff) % 1000000:06d}'


@transaction.atomic
def verify_authenticator(device_id, nonce, code):
    device = LoginAuthenticator.objects.select_for_update().filter(pk=device_id, nonce=nonce).first()
    if device is None:
        return 'Your authenticator is unavailable. Restart sign-in.'
    now = timezone.now()
    if device.blocked_until and device.blocked_until > now:
        return 'Too many attempts. Try again in five minutes.'
    secret = authenticator_secret(device)
    if secret is None:
        return 'Your authenticator is unavailable. Contact your administrator.'

    step = int(time.time()) // 30
    for candidate in (step, step - 1, step + 1):
        if candidate > device.last_step and hmac.compare_digest(totp_code(secret, candidate), code):
            device.last_step = candidate
            device.failed_attempts = 0
            device.blocked_until = None
            device.save(update_fields=['last_step', 'failed_attempts', 'blocked_until'])
            return None

    device.failed_attempts = 1 if device.blocked_until else device.failed_attempts + 1
    device.blocked_until = now + timedelta(minutes=5) if device.failed_attempts >= 5 else None
    device.save(update_fields=['failed_attempts', 'blocked_until'])
    return 'The code is invalid, expired or was already used.'

