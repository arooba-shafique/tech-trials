from django.urls import path

from .consumers import GpuLiveConsumer

websocket_urlpatterns = [
    path('ws/ai/gpu/live/', GpuLiveConsumer.as_asgi()),
]
