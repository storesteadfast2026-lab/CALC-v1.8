"""Request metadata shared by activity, import and estimate audit records."""

import logging
from functools import lru_cache
from ipaddress import ip_address, ip_network
from socket import AF_UNIX, socket
from uuid import uuid4

from django.conf import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=16)
def trusted_proxy_networks(values):
    networks = []
    for value in values:
        try:
            networks.append(ip_network(value))
        except ValueError:
            logger.error('Invalid AUDIT_TRUSTED_PROXY_NETWORKS entry: %s', value)
    return tuple(networks)


def _address(value):
    try:
        return ip_address(str(value).strip())
    except ValueError:
        return None


def get_request_ip(request, *, require_forwarded_client=False):
    if request is None:
        return None
    caddy_socket = settings.AUDIT_TRUSTED_CADDY_SOCKET
    if caddy_socket:
        # Gunicorn supplies the actual connection independently of HTTP headers.
        connection = request.META.get('gunicorn.socket')
        if isinstance(connection, socket) and connection.family == AF_UNIX:
            try:
                local_path = connection.getsockname()
            except OSError:
                return None
            if local_path == caddy_socket:
                forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
                client = _address(forwarded) if '%' not in forwarded else None
                return str(client) if client is not None else None

    peer = _address(request.META.get('REMOTE_ADDR', ''))
    if peer is None:
        return None
    if caddy_socket:
        return str(peer)
    networks = trusted_proxy_networks(tuple(settings.AUDIT_TRUSTED_PROXY_NETWORKS))

    def trusted(address):
        return any(address in network for network in networks)

    # Only a configured proxy may supply a forwarded client address. Walk from
    # the socket peer backwards so a client-supplied prefix cannot spoof the IP.
    if trusted(peer):
        forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
        if not forwarded and require_forwarded_client:
            return None
        if forwarded:
            chain = [_address(value) for value in forwarded.split(',')]
            if any(address is None for address in chain):
                return None if require_forwarded_client else str(peer)
            for address in reversed(chain):
                if not trusted(peer):
                    break
                peer = address
            if require_forwarded_client and trusted(peer):
                return None
    return str(peer)


def request_id(request):
    if not getattr(request, '_audit_request_id', None):
        request._audit_request_id = uuid4().hex
    return request._audit_request_id


def request_metadata(request):
    match = getattr(request, 'resolver_match', None)
    return {
        'method': request.method,
        'view': match.view_name if match else '(unmatched)',
        # Route patterns describe the action without saving tokens, search
        # terms, arbitrary URL contents, request bodies or query strings.
        'route': str(match.route) if match else '(unmatched)',
        'objects': {
            key: str(value)[:128]
            for key, value in (match.kwargs.items() if match else [])
            if key in {'object_id', 'pk', 'reference'}
        },
    }
