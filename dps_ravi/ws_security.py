"""WebSocket origin check.

Browsers do not apply CSRF protection to WebSockets, and ALLOWED_HOSTS is '*' here, so Channels'
AllowedHostsOriginValidator would accept any site. This only accepts a socket opened by a page served from the
same host (localhost, or the tunnel host when testing from a phone) or from an origin in CSRF_TRUSTED_ORIGINS.
"""
from fnmatch import fnmatch
from urllib.parse import urlparse

from django.conf import settings


class SameOriginValidator:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'websocket' and not self._allowed(scope):
            await receive()  # websocket.connect
            await send({'type': 'websocket.close', 'code': 4403})
            return
        return await self.app(scope, receive, send)

    @staticmethod
    def _allowed(scope):
        headers = dict(scope.get('headers') or [])
        origin = headers.get(b'origin', b'').decode('latin1')
        host = headers.get(b'host', b'').decode('latin1').lower()
        if not origin or not host:
            return False
        o = urlparse(origin)
        if (o.netloc or '').lower() == host:
            return True
        return any(fnmatch(f'{o.scheme}://{o.netloc}'.lower(), pattern.lower())
                   for pattern in getattr(settings, 'CSRF_TRUSTED_ORIGINS', []))
