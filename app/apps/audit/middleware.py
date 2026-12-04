from .activity import record_activity


class UserActivityMiddleware:
    """Record authenticated requests, retaining HTTP outcomes rather than bodies."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        actor = user if user.is_authenticated else None
        response = self.get_response(request)
        match = getattr(request, 'resolver_match', None)
        view = match.view_name if match else None
        if (
            actor is not None
            and not getattr(request, '_audit_auth_event', False)
            and view not in {
                'health_check', 'readiness_check', 'suburb_autocomplete',
                'product_autocomplete', 'saved_estimates_api:status',
            }
            and not request.path.startswith(('/static/', '/media/'))
        ):
            record_activity(
                request, 'USER_ACTIVITY',
                f'{request.method} {view or "(unmatched)"} returned HTTP {response.status_code}.',
                actor=actor,
                severity='WARNING' if response.status_code >= 400 else 'INFO',
                metadata={'status_code': response.status_code},
            )
        return response
