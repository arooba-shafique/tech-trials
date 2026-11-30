"""AI attendance on the local GPU face server (YOLO + SCRFD ensemble, ArcFace R100).

Django talks to the GPU server server-side (settings.AI_GPU_SERVER_URL), so the browser only
uploads photos to Django and the GPU server is never exposed.
"""
import base64
import json
import logging
import urllib.error
import urllib.request

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Max
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from academics.models import Class, StudentProfile
from academics.views import get_teacher

from .models import FaceEmbedding
from .services import normalize_embedding, trim_embeddings
from .views import _assigned_classes, _can_access_class, _class_subjects, _json_error, _photo_url, _require_teacher

logger = logging.getLogger('aiattendance.gpu')

GPU_MODEL_VERSION = 'glintr100-gpu-v1'
MAX_IMAGES = 12
MAX_IMAGE_BYTES = 25 * 1024 * 1024
DUPLICATE_SIM = 0.75  # different people almost never exceed this with ArcFace R100
# MiniFASNet V2 + V1SE average P(real). In our tests real faces scored 0.77-1.0, phone/printed photos 0.00-0.01.
SPOOF_REAL_THRESHOLD = 0.5


def _server_url():
    return getattr(settings, 'AI_GPU_SERVER_URL', 'http://127.0.0.1:8001').rstrip('/')


def _gpu_call(path, payload=None, timeout=120):
    url = _server_url() + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method='POST' if data else 'GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8')), None
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode('utf-8')).get('detail')
        except Exception:
            detail = None
        return None, f'GPU server error {exc.code}: {detail or exc.reason}'
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        return None, f'GPU server not reachable at {_server_url()} ({getattr(exc, "reason", exc)}). Start it with gpu_server\\run_server.ps1'


def _b64_files(files):
    out = []
    for f in files[:MAX_IMAGES]:
        if f.size > MAX_IMAGE_BYTES:
            raise ValueError(f'{f.name} is larger than 25 MB')
        out.append(base64.b64encode(f.read()).decode('ascii'))
    return out


def _gpu_counts(students):
    return dict(
        FaceEmbedding.objects.filter(student__in=students, model_version=GPU_MODEL_VERSION)
        .values('student_id').annotate(n=Count('id')).values_list('student_id', 'n')
    )


def _class_names(students):
    return {str(s.id): {'name': s.full_name, 'roll': s.roll_number or ''} for s in students}


def class_gallery_key(cls):
    """Cache key for the GPU server's copy of this class gallery (changes whenever enrollments change)."""
    stats = FaceEmbedding.objects.filter(student__student_class=cls, model_version=GPU_MODEL_VERSION)         .aggregate(n=Count('id'), last=Max('id'))
    if not stats['n']:
        return None
    return f'class{cls.id}-n{stats["n"]}-last{stats["last"]}'


def class_gallery(cls):
    gallery = {}
    for row in FaceEmbedding.objects.filter(student__student_class=cls, model_version=GPU_MODEL_VERSION)             .values('student_id', 'embedding'):
        gallery.setdefault(str(row['student_id']), []).append(row['embedding'])
    return gallery


def annotate_results(results, names):
    """Add names, apply the anti-spoof rule and pick the best match per student. Mutates results."""
    best = {}
    total_faces = unknown = spoof_blocked = 0
    for img_idx, res in enumerate(results):
        for f in res['faces']:
            total_faces += 1
            m = f.get('match')
            # a phone screen / printed photo never counts as present, whoever it shows
            f['spoof'] = f.get('p_real') is not None and f['p_real'] < SPOOF_REAL_THRESHOLD
            f['spoof_checked'] = f.get('p_real') is not None
            if f['spoof']:
                spoof_blocked += 1
                if m:
                    m.update(names.get(m['student_id'], {}))
                    m['spoof'] = True
                continue
            if m:
                m.update(names.get(m['student_id'], {}))
                prev = best.get(m['student_id'])
                if prev is None or m['sim'] > prev['sim']:
                    best[m['student_id']] = {'sim': m['sim'], 'confident': m['confident'], 'image': img_idx}
            else:
                unknown += 1
            for c in f.get('candidates', []):
                c.update(names.get(c['student_id'], {}))
    return best, total_faces, unknown, spoof_blocked


def _teacher_class(request, class_id):
    teacher, err = _require_teacher(request)
    if err:
        return None, None, err
    cls = get_object_or_404(Class, id=class_id)
    if not _can_access_class(request.user, teacher, cls):
        return None, None, _json_error('You do not have access to this class', 403)
    return teacher, cls, None


# ───────────────────────────── page ─────────────────────────────

@login_required(login_url='teacher_login')
def ai_gpu_page(request):
    teacher = get_teacher(request)
    if not teacher:
        logout(request)
        return redirect('teacher_login')
    classes = _assigned_classes(teacher)
    for cls in classes:
        students = StudentProfile.objects.filter(student_class=cls)
        cls.total_students = students.count()
        cls.gpu_enrolled = len(_gpu_counts(students))
    return render(request, 'aiattendance/ai_gpu.html', {
        'teacher': teacher,
        'assigned_classes': classes,
        'today': timezone.now().date(),
    })


# ───────────────────────────── API ─────────────────────────────

@require_GET
def api_gpu_health(request):
    _, err = _require_teacher(request)
    if err:
        return err
    data, error = _gpu_call('/health', timeout=5)
    if error:
        return JsonResponse({'ok': False, 'error': error})
    return JsonResponse({'ok': True, 'server': data})


@require_GET
def api_gpu_roster(request, class_id):
    _, cls, err = _teacher_class(request, class_id)
    if err:
        return err
    students = StudentProfile.objects.filter(student_class=cls).order_by('roll_number', 'full_name')
    counts = _gpu_counts(students)
    return JsonResponse({
        'ok': True,
        'class': {'id': cls.id, 'name': str(cls)},
        'subjects': _class_subjects(cls),
        'students': [
            {'id': s.id, 'name': s.full_name, 'roll': s.roll_number or '', 'photo': _photo_url(s),
             'enrolled': counts.get(s.id, 0)}
            for s in students
        ],
    })


@require_POST
def api_gpu_enroll(request):
    """Enroll one student from uploaded photos / camera captures and/or the profile photo."""
    teacher, err = _require_teacher(request)
    if err:
        return err
    student = get_object_or_404(StudentProfile, id=request.POST.get('student_id'))
    if not student.student_class or not _can_access_class(request.user, teacher, student.student_class):
        return _json_error('You do not have access to this student', 403)

    try:
        images = _b64_files(request.FILES.getlist('images'))
    except ValueError as exc:
        return _json_error(exc)
    source = 'capture' if request.POST.get('source') == 'capture' else 'photo'
    if request.POST.get('use_profile') == '1':
        if not student.profile_picture:
            return _json_error('Student has no profile photo')
        with student.profile_picture.open('rb') as fh:
            images.append(base64.b64encode(fh.read()).decode('ascii'))
    if not images:
        return _json_error('No images given')

    data, error = _gpu_call('/embed', {'images': images})
    if error:
        return _json_error(error, 502)

    # vectors of the other students in this class, to catch the same face/photo used for two students
    others = list(
        FaceEmbedding.objects.filter(student__student_class=student.student_class, model_version=GPU_MODEL_VERSION)
        .exclude(student=student).values_list('student__full_name', 'embedding')
    )

    created, problems, warnings = 0, [], []
    for i, r in enumerate(data.get('results', []), start=1):
        if not r.get('ok'):
            problems.append(f'Image {i}: {r.get("error")}')
            continue
        if r.get('warning'):
            warnings.append(f'Image {i}: {r["warning"]}')
        vec = r['embedding']
        dup = max(((sum(a * b for a, b in zip(vec, other)), name) for name, other in others), default=None)
        if dup and dup[0] >= DUPLICATE_SIM:
            warnings.append(f'Image {i}: this face is {round(dup[0] * 100)}% similar to {dup[1]} — same person or same photo?')
        FaceEmbedding.objects.create(
            student=student,
            school=getattr(student, 'school', None),
            embedding=normalize_embedding(r['embedding']),
            source=source,
            quality=float(r.get('score') or 0),
            model_version=GPU_MODEL_VERSION,
        )
        created += 1
    total = trim_embeddings(student.id, GPU_MODEL_VERSION)
    if not created:
        return _json_error('; '.join(problems) or 'No face found')
    return JsonResponse({'ok': True, 'student_id': student.id, 'created': created, 'total': total,
                         'problems': problems, 'warnings': warnings})


@require_POST
def api_gpu_enroll_delete(request, student_id):
    teacher, err = _require_teacher(request)
    if err:
        return err
    student = get_object_or_404(StudentProfile, id=student_id)
    if not student.student_class or not _can_access_class(request.user, teacher, student.student_class):
        return _json_error('You do not have access to this student', 403)
    deleted, _ = FaceEmbedding.objects.filter(student=student, model_version=GPU_MODEL_VERSION).delete()
    return JsonResponse({'ok': True, 'deleted': deleted})


@require_POST
def api_gpu_recognize(request):
    """Batch: detect + recognize all faces in up to MAX_IMAGES class photos."""
    _, cls, err = _teacher_class(request, request.POST.get('class_id'))
    if err:
        return err
    try:
        images = _b64_files(request.FILES.getlist('images'))
    except ValueError as exc:
        return _json_error(exc)
    if not images:
        return _json_error('Upload or capture at least one photo')

    students = StudentProfile.objects.filter(student_class=cls)
    emb_qs = FaceEmbedding.objects.filter(student__in=students, model_version=GPU_MODEL_VERSION)
    stats = emb_qs.aggregate(n=Count('id'), last=Max('id'))
    if not stats['n']:
        return _json_error('No GPU face enrollments for this class yet — enroll students first')
    # The GPU server caches the gallery under this key, so live frames don't resend every vector.
    gallery_id = f'class{cls.id}-n{stats["n"]}-last{stats["last"]}'

    try:
        threshold = min(0.9, max(0.15, float(request.POST.get('threshold') or 0.36)))
    except ValueError:
        threshold = 0.36
    mode = request.POST.get('mode')
    payload = {
        'images': images,
        # anti-spoof (MiniFASNet + phone/screen detector) follows the page's toggle; on unless the toggle sends 0
        'options': {'tiles': request.POST.get('tiles', '1') == '1', 'spoof': request.POST.get('spoof', '1') != '0',
                    'yolo': True, 'scrfd': True, 'embed': True,
                    'mode': mode if mode in ('max', 'live') else 'balanced'},
        'gallery_id': gallery_id,
        'threshold': threshold,
        'review_threshold': max(0.15, threshold - 0.08),
    }
    data, error = _gpu_call('/analyze', payload, timeout=300)
    if error and 'gallery_unknown' in error:
        gallery = {}
        for row in emb_qs.values('student_id', 'embedding'):
            gallery.setdefault(str(row['student_id']), []).append(row['embedding'])
        payload['gallery'] = gallery
        data, error = _gpu_call('/analyze', payload, timeout=300)
    if error:
        return _json_error(error, 502)

    names = _class_names(students)
    best, total_faces, unknown, spoof_blocked = annotate_results(data['results'], names)

    logger.info('AI recognize class=%s mode=%s spoof=%s faces=%s', cls.id, mode, payload['options']['spoof'], '; '.join(
        f"{(f.get('match') or {}).get('name', 'unknown')} {int(f.get('size', 0))}px "
        f"p_real={f.get('p_real')} {'SPOOF' if f.get('spoof') else 'ok'}"
        for res in data['results'] for f in res['faces']) or 'none')

    return JsonResponse({
        'ok': True,
        'results': data['results'],
        'present': best,
        'summary': {
            'images': len(images),
            'faces': total_faces,
            'recognized': len(best),
            'unknown': unknown,
            'spoof_blocked': spoof_blocked,
            'spoof_check': payload['options']['spoof'],
            'students': students.count(),
            'gpu_ms': data.get('total_ms'),
            'threshold': threshold,
        },
    })
