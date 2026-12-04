from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

from .activity import record_activity


@receiver(user_logged_in, dispatch_uid='audit.user_logged_in')
def login_success(sender, request, user, **kwargs):
    record_activity(request, 'USER_LOGIN', 'User signed in.', actor=user)
    if request is not None:
        request._audit_auth_event = True


@receiver(user_logged_out, dispatch_uid='audit.user_logged_out')
def logout_success(sender, request, user, **kwargs):
    if user is not None:
        record_activity(request, 'USER_LOGOUT', 'User signed out.', actor=user)
    if request is not None:
        request._audit_auth_event = True


@receiver(user_login_failed, dispatch_uid='audit.user_login_failed')
def login_failed(sender, credentials, request, **kwargs):
    # Explicit allowlist: never store credentials, even Django's cleaned dict.
    record_activity(
        request, 'USER_LOGIN_FAILED', 'Sign-in failed.', severity='WARNING',
        metadata={'attempted_username': str(credentials.get('username', ''))[:150]},
    )
    if request is not None:
        request._audit_auth_event = True
