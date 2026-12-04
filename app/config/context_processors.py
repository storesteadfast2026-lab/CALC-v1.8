from django.conf import settings


def software_version(request):
    """Expose the configured software version to every rendered interface."""
    context = {'software_version': settings.APP_VERSION}
    if request.path.startswith('/admin/') and request.user.is_authenticated:
        from apps.authentication_gateway.admin_interface import interface_preferences
        context['admin_interface_preferences'] = interface_preferences()
    return context
