"""Live GPU attendance over WebSocket.

Browser  ──ws /ws/ai/gpu/live/──►  Django (this consumer)  ──ws /ws/live──►  local GPU face server

Why: the HTTP path sends every live frame as a multipart upload, Django base64-encodes it into JSON and opens
a new HTTP request to the GPU server. Here one socket stays open per live session and each frame is a single
binary message (4-byte sequence number + JPEG bytes) forwarded as-is, so a frame costs no base64, no JSON
encoding of the image and no new connection. The GPU server stays private: only Django talks to it.

Browser → Django
  text   {"type":"config","class_id":..,"mode":"live"|"balanced","tiles":bool,"spoof":bool,"threshold":float}
  binary 4-byte big-endian seq + JPEG
Django → browser
  {"type":"ready","class_id":..}                          config accepted, frames can be sent
  {"type":"result","seq":n,"results":[..],"summary":{..}}  same shape as /api/ai/gpu/recognize/
  {"type":"error","seq":n|null,"error":"..","fatal":bool}  fatal: the socket is closing, use the HTTP path
"""
import asyncio
import json
import logging
import struct
from urllib.parse import urlparse

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncWebsocketConsumer
from django.conf import settings
from django.utils import timezone

from academics.models import Class, StudentProfile

from .gpu_views import _class_names, _server_url, annotate_results, class_gallery, class_gallery_key
from .views import _can_access_class

logger = logging.getLogger('aiattendance.gpu')

MAX_FRAME_BYTES = 8 * 1024 * 1024
CONNECT_TIMEOUT = 5


def _gpu_ws_url():
    explicit = getattr(settings, 'AI_GPU_WS_URL', '')
    if explicit:
        return explicit
    u = urlparse(_server_url())
    return f"{'wss' if u.scheme == 'https' else 'ws'}://{u.netloc}{u.path.rstrip('/')}/ws/live"


@database_sync_to_async
def _teacher_for(user):
    from academics.models import TeacherProfile
    if not user or not user.is_authenticated:
        return None
    if not user.is_superuser:
        school = getattr(user, 'school', None)  # same rule as TrialExpiryMiddleware
        if school and school.trial_end_date and timezone.now() > school.trial_end_date:
            return None
    teacher = TeacherProfile.objects.filter(user=user).first()
    if not teacher and user.is_superuser:
        teacher = TeacherProfile.objects.first()
    return teacher


@database_sync_to_async
def _load_class(user, teacher, class_id):
    """(class, names, gallery_key) or raises ValueError with a message for the teacher."""
    try:
        cls = Class.objects.get(id=int(class_id))
    except (Class.DoesNotExist, TypeError, ValueError):
        raise ValueError('Class not found')
    if not _can_access_class(user, teacher, cls):
        raise ValueError('You do not have access to this class')
    key = class_gallery_key(cls)
    if not key:
        raise ValueError('No GPU face enrollments for this class yet — enroll students first')
    return cls, _class_names(StudentProfile.objects.filter(student_class=cls)), key


class GpuLiveConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.user = self.scope.get('user')
        self.teacher = await _teacher_for(self.user)
        self.gpu = None
        self.reader = None
        self.cls = None
        self.names = {}
        self.ready = False
        self.spoof_check = True
        self.gpu_lock = asyncio.Lock()
        if not self.teacher:
            await self.close(code=4403)
            return
        await self.accept()

    async def disconnect(self, code):
        await self._close_gpu()

    # ───────── browser → GPU ─────────
    async def receive(self, text_data=None, bytes_data=None):
        if bytes_data is not None:
            await self._frame(bytes_data)
            return
        try:
            msg = json.loads(text_data or '{}')
        except ValueError:
            await self._error('bad json')
            return
        if msg.get('type') == 'config':
            await self._configure(msg)
        else:
            await self._error(f'unknown message type {msg.get("type")!r}')

    async def _frame(self, data):
        seq = struct.unpack('>I', data[:4])[0] if len(data) >= 4 else None
        if len(data) < 5 or len(data) > MAX_FRAME_BYTES:
            await self._error('frame size out of range', seq)
            return
        if not self.ready or self.gpu is None:
            await self._error('not configured yet', seq)
            return
        try:
            await self.gpu.send(data)  # same framing on both hops: forwarded without copying into JSON
        except Exception as exc:
            await self._fatal(f'GPU server connection lost ({exc})')

    async def _configure(self, msg):
        try:
            cls, names, key = await _load_class(self.user, self.teacher, msg.get('class_id'))
        except ValueError as exc:
            await self._error(str(exc), fatal=False)
            return
        try:
            threshold = min(0.9, max(0.15, float(msg.get('threshold') or 0.36)))
        except (TypeError, ValueError):
            threshold = 0.36
        mode = msg.get('mode')
        self.spoof_check = msg.get('spoof', True) is not False
        cfg = {
            'type': 'config',
            'gallery_id': key,
            'options': {'tiles': bool(msg.get('tiles')), 'spoof': self.spoof_check,
                        'mode': mode if mode in ('balanced', 'max', 'live') else 'live'},
            'threshold': threshold,
            'review_threshold': max(0.15, threshold - 0.08),
        }
        self.ready = False
        self.cls, self.names = cls, names
        try:
            await self._ensure_gpu()
            await self.gpu.send(json.dumps(cfg))
        except Exception as exc:
            await self._fatal(f'GPU server not reachable at {_gpu_ws_url()} ({exc}). Start it with gpu_server\\run_server.ps1')

    async def _ensure_gpu(self):
        async with self.gpu_lock:
            if self.gpu is not None:
                return
            from websockets.asyncio.client import connect
            self.gpu = await asyncio.wait_for(
                connect(_gpu_ws_url(), max_size=32 * 1024 * 1024, compression=None, open_timeout=CONNECT_TIMEOUT,
                        ping_interval=20, ping_timeout=20),
                CONNECT_TIMEOUT + 1)
            self.reader = asyncio.create_task(self._read_gpu(self.gpu))

    # ───────── GPU → browser ─────────
    async def _read_gpu(self, gpu):
        try:
            async for raw in gpu:
                msg = json.loads(raw)
                kind = msg.get('type')
                if kind == 'result':
                    await self._result(msg)
                elif kind == 'need_gallery':
                    gallery = await database_sync_to_async(class_gallery)(self.cls)
                    await gpu.send(json.dumps({'type': 'gallery', 'gallery_id': msg.get('gallery_id'), 'gallery': gallery}))
                elif kind == 'configured':
                    self.ready = True
                    await self.send(text_data=json.dumps({'type': 'ready', 'class_id': self.cls.id if self.cls else None}))
                elif kind == 'error':
                    await self._error(msg.get('error') or 'GPU error', msg.get('seq'))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning('GPU live socket ended: %s', exc)
        if self.gpu is gpu:  # the GPU side went away on its own: tell the page so it can fall back
            self.gpu = None
            self.ready = False
            await self._fatal('GPU server connection closed')

    async def _result(self, msg):
        res = msg['result']
        best, faces, unknown, spoof_blocked = annotate_results([res], self.names)
        await self.send(text_data=json.dumps({
            'type': 'result',
            'seq': msg.get('seq'),
            'ok': True,
            'results': [res],
            'present': best,
            'summary': {'images': 1, 'faces': faces, 'recognized': len(best), 'unknown': unknown,
                        'spoof_blocked': spoof_blocked, 'spoof_check': self.spoof_check,
                        'gpu_ms': msg.get('gpu_ms')},
        }, separators=(',', ':')))

    # ───────── helpers ─────────
    async def _error(self, text, seq=None, fatal=False):
        try:
            await self.send(text_data=json.dumps({'type': 'error', 'seq': seq, 'error': text, 'fatal': fatal}))
        except Exception:
            pass

    async def _fatal(self, text):
        await self._error(text, fatal=True)
        await self._close_gpu()
        try:
            await self.close(code=4502)
        except Exception:
            pass

    async def _close_gpu(self):
        gpu, self.gpu, self.ready = self.gpu, None, False
        reader, self.reader = self.reader, None
        if reader and reader is not asyncio.current_task():
            reader.cancel()
        if gpu is not None:
            try:
                await gpu.close()
            except Exception:
                pass
