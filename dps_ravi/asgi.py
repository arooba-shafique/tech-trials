"""
ASGI config for dps_ravi project.

HTTP goes to Django as usual. When Django Channels is installed, WebSocket connections are served too
(live GPU attendance: /ws/ai/gpu/live/). `manage.py runserver` uses this automatically through Daphne.
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'dps_ravi.settings')

django_asgi_app = get_asgi_application()

try:
    from channels.auth import AuthMiddlewareStack
    from channels.routing import ProtocolTypeRouter, URLRouter
except ImportError:  # deployments without Channels: plain HTTP only
    application = django_asgi_app
else:
    from aiattendance.routing import websocket_urlpatterns
    from dps_ravi.ws_security import SameOriginValidator

    application = ProtocolTypeRouter({
        'http': django_asgi_app,
        'websocket': SameOriginValidator(AuthMiddlewareStack(URLRouter(websocket_urlpatterns))),
    })
