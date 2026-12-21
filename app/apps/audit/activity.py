import logging

from django.db import DatabaseError, transaction

from .models import AuditEvent
from .request_context import get_request_ip, request_id, request_metadata

logger = logging.getLogger(__name__)


def record_activity(
    request, event_type, message, *, actor=None, severity='INFO', metadata=None,
    require_forwarded_client=False,
):
    # Non-HTTP authentication (management commands, for example) has no request.
    if request is None or not request.path:
        return
    details = request_metadata(request)
    if actor is not None and actor.is_authenticated:
        details['username'] = actor.get_username()
    else:
        actor = None
    details.update(metadata or {})
    try:
        # A failed audit insert must not break login or roll back a completed
        # business action. A savepoint keeps enclosing transactions usable.
        with transaction.atomic():
            AuditEvent.objects.create(
                actor=actor, event_type=event_type, message=message,
                severity=severity, metadata=details,
                ip_address=get_request_ip(request, require_forwarded_client=require_forwarded_client),
                request_id=request_id(request),
            )
    except DatabaseError:
        logger.exception('Could not persist activity audit event %s', event_type)
