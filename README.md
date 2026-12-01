# Institution Management System

A Django-based school management system with role-based dashboards for admins, teachers, students, and parents. Includes HR/payroll management, activity audit logging, timetable scheduling and **AI face-recognition attendance** — in the browser, or on a local NVIDIA GPU for whole-class, real-time attendance.

## Live Demo

[tech-trials.vercel.app](https://tech-trials.vercel.app)

> The GPU attendance described below runs on a local PC with an NVIDIA graphics card. The Vercel demo has the rest of the app.

---

## Contents

1. [What's new in this update](#whats-new-in-this-update)
2. [Features](#features)
3. [Requirements](#requirements)
4. [Step-by-step setup](#step-by-step-setup)
5. [Using GPU AI Attendance](#using-gpu-ai-attendance)
6. [Testing on a phone (HTTPS tunnel)](#testing-on-a-phone-https-tunnel)
7. [Configuration (environment variables)](#configuration-environment-variables)
8. [AI models used](#ai-models-used)
9. [Measured performance (RTX 3060)](#measured-performance-rtx-3060)
10. [Project structure](#project-structure)
11. [New URLs and API endpoints](#new-urls-and-api-endpoints)
12. [Troubleshooting](#troubleshooting)
13. [Security notes](#security-notes)

---

## What's new in this update

Everything that existed before (dashboards, academics, HR/payroll, activity log, the in-browser AI attendance) is unchanged. This update **adds**:

| Area | What was added |
|------|----------------|
| **GPU face server** (`gpu_server/`) | A local FastAPI service that runs on the NVIDIA GPU: two face detectors (SCRFD-10G + YOLOv12-L, fused with Weighted Box Fusion and tiling for small/far faces), ArcFace R100 recognition, MiniFASNet V2 + V1SE anti-spoofing and a YOLO11 phone/screen detector. FP16 models for speed. |
| **GPU AI Attendance page** | Teacher → Attendance → **GPU AI Attendance** (`/teacher/ai-attendance/gpu/`). |
| **Option 1 — Live camera** | Continuous camera: every face in the frame (15–20+ students) is recognized and **marked Present automatically** after it is seen in N frames. Boxes follow faces in real time with an animated dot-mesh face scan. |
| **Option 2 — Snap / Photo** | Snap a frame or upload class photos (up to 12); each one is recognized right away and the students in it are marked Present. Results from several snaps add up. |
| **WebSocket live stream** | Live frames go to the PC over one WebSocket as binary JPEG (no upload request, no base64 per frame). Falls back to HTTP automatically if the socket is unavailable and switches back when it returns. Only logged-in teachers from the same site can connect. |
| **Faster GPU engine** | One ONNX Runtime session per input shape and the anti-spoof models running in parallel with recognition: a live frame with anti-spoof ON went from ~300 ms to ~75 ms (1 face) and ~140 ms (28 faces). |
| **Engine switch** | Live mode can use the **GPU (RTX) engine** or the **previous in-browser engine**, and can be switched while live is running. |
| **Anti-spoof ON/OFF toggle** | Blocks faces shown on a phone, screen or printed photo (MiniFASNet ensemble + phone/screen detector). Enforced on the server. Students flagged as spoof in >20% of frames are never marked. |
| **Review list** | The class list under the camera updates live; manual changes (e.g. Leave) are kept; **Save** also marks the absent students. |
| **GPU face enrollment** | Enroll students from their profile photo, uploaded photos or camera captures; warns when the same face is enrolled for two students. |
| **Demo data script** | `scripts/seed_demo_data.py` adds classes, 48 dummy students + parents, subjects, teacher assignments, a clash-free timetable, homework, exams, results and two weeks of attendance. |
| **Phone testing** | `CSRF_EXTRA_ORIGINS` setting so the app works through an HTTPS tunnel (Cloudflare) while processing stays on the PC's GPU. |
| **Small fixes** | Browser-engine and GPU face vectors are kept apart (different models); per-model embedding trimming; request logging for the GPU recognizer. |

---

## Features

### Role-Based Dashboards
- **Admin Dashboard** - Full school overview: students, teachers, parents, classes, subjects, attendance stats, HR data
- **Admin Manager Dashboard** - Manage admin managers with limited admin access
- **Teacher Dashboard** - View assigned classes/subjects, mark attendance, manage homework, create exams, upload results, view timetable
- **Student Dashboard** - View attendance, results, homework, timetable
- **Parent Dashboard** - Track children's attendance, results, homework, timetable

### Academic Management
- Classes, subjects, and teacher-subject-class assignments
- Student attendance marking (per subject per day)
- Exam creation and result upload with pass/fail calculation
- Homework management with file attachments
- Weekly timetable management

### AI Attendance
- **Browser AI attendance** (existing): YuNet + MobileFaceNet + MiniFASNet running in the browser (WebAssembly)
- **GPU AI attendance** (new): live camera or snap/photo, auto-mark present, anti-spoof toggle, engine switch, real-time tracking

### HR and Payroll
- Employee CRUD with search and filter
- Salary configuration and bulk monthly salary generation
- Salary slip generation and CSV export for bank transfers
- Monthly attendance summary tracking

### Activity Logging
- Tracks user actions: login, logout, page visits, create, update, delete
- Active session viewer with force-logout capability

### Other Features
- Separate login portals for each role
- Password reset via email
- School-level trial expiry system
- Multi-school support

## Tech Stack

| Component | Technology |
|-----------|-----------|
| Backend | Python, Django |
| Frontend | HTML, CSS, JavaScript |
| Database | SQLite (dev), PostgreSQL (prod) |
| Deployment | Vercel |
| GPU AI server | Python 3.11, FastAPI, ONNX Runtime GPU (CUDA 12), PyTorch, Ultralytics |
| Browser AI | ONNX Runtime Web (WebAssembly) |

---

## Requirements

### For the web app (everyone)
| Item | Version / note |
|------|----------------|
| Python | 3.12 – 3.14 (tested on 3.14.6) |
| Git | any recent version |
| Packages | `requirements.txt` (Django 6.0.2, Pillow, WhiteNoise, gunicorn, dj-database-url, psycopg2-binary, user-agents, openpyxl, …) |
| Browser | Chrome or Edge (camera access needs `localhost` or HTTPS) |

> On Python 3.14, `psycopg2-binary==2.9.10` has no prebuilt wheel. For local SQLite use you can install a newer one: `pip install "psycopg2-binary>=2.9.11"` (PostgreSQL is only used in production).

### For GPU AI attendance (optional)
| Item | Version / note |
|------|----------------|
| GPU | NVIDIA, 6 GB+ VRAM recommended (developed on **RTX 3060 12 GB**) |
| NVIDIA driver | recent (CUDA 12 capable). No separate CUDA toolkit needed — the CUDA/cuDNN DLLs come with the PyTorch wheel |
| Python | **3.11** (separate venv inside `gpu_server/`) |
| Packages | `gpu_server/requirements.txt` + PyTorch `2.14.1+cu126` |
| Disk | ~3.5 GB for PyTorch + ~550 MB for models |
| Webcam | any USB/laptop webcam (or a phone camera via DroidCam / OBS virtual camera) |

### For phone testing (optional)
| Item | Note |
|------|------|
| `cloudflared` | Cloudflare tunnel client (free quick tunnels, no account needed) |

---

## Step-by-step setup

All commands are for **Windows PowerShell**, run from the project folder unless stated otherwise.

### 1. Get the code

```powershell
git clone https://github.com/arooba-shafique/tech-trials.git
cd tech-trials
git checkout updated
```

### 2. Web app: virtual environment and packages

```powershell
python -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install -r requirements.txt
# for GPU live attendance over WebSocket (local PC only):
.\venv\Scripts\python.exe -m pip install -r requirements-live.txt
```

`requirements-live.txt` adds Django Channels, Daphne and websockets. With them, `manage.py runserver` runs on Daphne
(you will see `Starting ASGI/Daphne` in the console) and serves the live WebSocket. Without them everything still
works and live frames use HTTP instead. Production (Vercel / PythonAnywhere) does not need them.

### 3. Database

```powershell
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py loaddata fixtures\initial_admin.json
```

### 4. Create your own admin login

```powershell
.\venv\Scripts\python.exe manage.py createsuperuser
```

### 5. (Optional) Demo data

Creates a school, teachers, classes, dummy students and parents, timetable, homework, exams, results and attendance history. Safe to run again — it only adds what is missing.

```powershell
.\venv\Scripts\python.exe create_dummy_data.py
.\venv\Scripts\python.exe scripts\seed_demo_data.py
```

> `create_dummy_data.py` creates the school, `hr_manager` (password `admin123`) and 8 teachers (password `teacher123`). It stops at its salary-config step on the current models; the users and teachers it creates before that are what `seed_demo_data.py` needs.
> Demo logins: students `s9b01` … / `student123`, parents `p9b01` … / `parent123`. Local test values only.

### 6. Run the web app

```powershell
$env:DEBUG = "True"
.\venv\Scripts\python.exe manage.py runserver
```

Open http://localhost:8000. Login portals: `/admin/` (superuser), `/admin-login/` (admin manager), `/teacher/login/`, `/student/login/`, `/parent/login/`.

At this point everything except **GPU** AI attendance works (the browser AI attendance works too).

### 7. GPU server: Python 3.11 environment

```powershell
cd gpu_server
py -3.11 -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install torch==2.14.1 torchvision==0.29.1 --index-url https://download.pytorch.org/whl/cu126
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

> If pip reports `from versions: none` on a slow connection, add `--timeout 120 --retries 8`.

Check that the GPU is visible:

```powershell
.\venv\Scripts\python.exe -c "import torch, onnxruntime as ort; print(torch.cuda.get_device_name(0)); print(ort.get_available_providers())"
```

You should see your GPU name and `CUDAExecutionProvider`.

### 8. GPU server: download the models (once)

```powershell
.\venv\Scripts\python.exe setup_models.py
```

Downloads ~550 MB into `gpu_server/models/` (not committed to git) and makes FP16 copies of the detector and recognizer.

### 9. Run the GPU server

```powershell
.\run_server.ps1
```

It listens on http://127.0.0.1:8001 (only this PC). Check http://127.0.0.1:8001/health — it lists the GPU and loaded models.

Keep **both** servers running: Django (step 6) and the GPU server (step 9).

### 10. Enroll faces and take attendance

1. Log in as a teacher → **Attendance** → **GPU AI Attendance**.
2. Choose the class → **👤 Enrollment** tab → enroll each student (profile photo, upload, or camera). 3–5 photos per student give the best accuracy.
3. **📸 Attendance** tab → choose subject → **🔴 Live camera** or **📸 Snap / Photo** (see below).

---

## Using GPU AI Attendance

Page: `/teacher/ai-attendance/gpu/` (also linked from the Teacher Dashboard → Attendance).

### Common settings (top of the attendance card)
| Setting | What it does |
|---------|--------------|
| **Auto-mark present** | Saves a student as Present the moment they are recognized (needs a subject). |
| **Anti-spoof ON/OFF** | ON = faces on a phone, screen or printed photo are blocked and never marked. |
| **Match threshold** | Cosine similarity needed to accept a match (default 0.36). Higher = stricter. |

### Option 1 — 🔴 Live camera
1. Choose class and subject, press **Start live attendance**, allow the camera.
2. **Engine**: `GPU (RTX) — new` (default) or `Browser (previous setup)`. Can be changed while running.
3. **Quality** (GPU engine): `Fast` (SCRFD on the full frame, best for live) or `Accurate` (YOLO + SCRFD with tiling, for far faces).
4. **Present after N frames**: a student is marked only after N recognitions (default 2).
5. Recognized students appear on the right ("💾 saved") and in the review list below, live.
6. **Stop & review** → check the list → **Save attendance** (also saves the absent ones).

How live tracking works with the GPU engine: a light YuNet detector runs in the browser on every frame to move the boxes in real time, while the GPU server does detection, recognition and anti-spoofing in the background and attaches names to the tracked faces.

How frames reach the GPU: the page opens one WebSocket to Django (`/ws/ai/gpu/live/`), and Django keeps one WebSocket
to the GPU server (`/ws/live`). Each frame is a single binary message (4-byte frame number + JPEG), passed through
without re-encoding; two frames are in flight so the GPU never waits. The info line under the camera shows
`GPU engine (WebSocket)`, or `(HTTP)` when it had to fall back (for example if Channels is not installed).
Changing Quality, Anti-spoof or threshold while live applies on the next frame without reconnecting.

```
Browser ──wss /ws/ai/gpu/live/──► Django (login + class check, names, anti-spoof rule) ──ws /ws/live──► GPU server
```

### Option 2 — 📸 Snap / Photo
1. **Open camera** → **Snap & mark**, or **Upload photos** (up to 12).
2. Each photo is recognized right away; recognized students are marked Present.
3. Snap the class from different sides — results add up. **Re-run all photos** after changing the threshold.
4. Mode `Balanced` (default) or `Max accuracy`; **Tiling** finds small/far faces in big photos.

### Enrollment tab
- **⚡ Enroll all from profile photos**, or per student: **Profile photo / Upload / Camera**, **Clear**.
- A warning appears if the new face is ≥75% similar to another student in the class (same person or same photo used twice).
- GPU enrollments and browser-engine enrollments are separate (different models). The browser engine uses the old **Face Enrollment** page.

---

## Testing on a phone (HTTPS tunnel)

Phone browsers only allow the camera on HTTPS. A Cloudflare quick tunnel gives a temporary HTTPS link to your PC; the phone only shows the page — **all AI processing stays on the PC's GPU**.

1. Install `cloudflared` (https://github.com/cloudflare/cloudflared/releases).
2. Start Django with the tunnel origin trusted:
   ```powershell
   $env:DEBUG = "True"; $env:CSRF_EXTRA_ORIGINS = "https://*.trycloudflare.com"
   .\venv\Scripts\python.exe manage.py runserver
   ```
3. Start the GPU server (step 9).
4. Start the tunnel and copy the `https://….trycloudflare.com` link it prints:
   ```powershell
   cloudflared tunnel --no-autoupdate --url http://localhost:8000
   ```
5. Open the link on the phone, log in as a teacher, use **GPU AI Attendance** with `Engine: GPU (RTX)`.

The link is public while the tunnel runs and changes every time. Stop the tunnel (Ctrl+C) when done.

---

## Configuration (environment variables)

### Django (`dps_ravi/settings.py`)
| Variable | Default | Purpose |
|----------|---------|---------|
| `DEBUG` | `False` | `True` for local development |
| `SECRET_KEY` | dev key | Set a real secret in production |
| `ALLOWED_HOSTS` | `*` | Comma-separated hosts |
| `DATABASE_URL` | (SQLite) | PostgreSQL URL in production |
| `CUSTOM_DOMAIN` | — | Adds `https://<domain>` to CSRF trusted origins |
| `CSRF_EXTRA_ORIGINS` | — | **New.** Extra trusted origins, e.g. `https://*.trycloudflare.com` |
| `AI_GPU_SERVER_URL` | `http://127.0.0.1:8001` | **New.** Where Django finds the GPU face server |
| `AI_GPU_WS_URL` | derived (`ws://127.0.0.1:8001/ws/live`) | **New.** GPU server WebSocket for live frames |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS` | — | Password-reset email (SMTP; blocked on Vercel — use Resend instead) |
| `RESEND_API_KEY` | — | Password-reset email via Resend HTTP API (recommended on Vercel) |
| `RESEND_FROM_EMAIL` | `onboarding@resend.dev` | Sender address for Resend (must be a verified domain or the shared test address) |

### GPU server (`gpu_server/face_engine.py`)
| Variable | Default | Purpose |
|----------|---------|---------|
| `FACE_MODELS_DIR` | `gpu_server/models` | Model folder |
| `FACE_SCRFD_MODEL` | `scrfd_10g_bnkps_fp16.onnx` (FP32 if no FP16 copy) | Detector 1 |
| `FACE_YOLO_MODEL` | `yolov12l-face.onnx` | Detector 2 |
| `FACE_REC_MODEL` | `glintr100_fp16.onnx` | Recognizer |
| `FACE_SPOOF_MODEL`, `FACE_SPOOF2_MODEL` | `minifasnet_v2.onnx`, `minifasnet_v1se.onnx` | Anti-spoof ensemble |
| `FACE_SPOOF_MIN_FACE` | `32` | Smallest face (px) checked for spoofing |
| `FACE_SCREEN_MODEL` | `yolo11s.pt` | Phone/laptop/monitor detector |

Django thresholds live in `aiattendance/gpu_views.py`: `SPOOF_REAL_THRESHOLD = 0.5`, `DUPLICATE_SIM = 0.75`, default match threshold 0.36.

---

## AI models used

### GPU engine (`gpu_server/`, runs on the NVIDIA GPU)
| Task | Model | Source |
|------|-------|--------|
| Face detection | **SCRFD-10G** with 5 landmarks (FP16) | InsightFace `antelopev2` |
| Face detection 2 | **YOLOv12-L face** (photos and "Accurate" live) | akanametov/yolo-face |
| Fusion | Weighted Box Fusion + overlapping tiles | `ensemble-boxes` |
| Recognition | **ArcFace R100, Glint360K** (`glintr100`, FP16, 512-d) | InsightFace `antelopev2` |
| Anti-spoof | **MiniFASNet V2** (2.7× crop) + **MiniFASNet V1SE** (4.0× crop), averaged | Silent-Face / yakhyo/face-anti-spoofing |
| Phone/screen detection | **YOLO11s** (COCO: cell phone, laptop, tv) | Ultralytics |

### Browser engine (previous setup, runs in the browser)
| Task | Model |
|------|-------|
| Face detection | YuNet (OpenCV, 2023mar) |
| Recognition | ArcFace MobileFaceNet |
| Anti-spoof | MiniFASNet V2 |
| Tracking | ByteTrack |

YuNet is also used by the GPU page as the real-time box tracker in the browser.

---

## Measured performance (RTX 3060)

| Test | Result |
|------|--------|
| 4K class photo, 40 faces of 20–200 px, balanced mode | 40/40 found, 0 false detections, ~1.05 s |
| Same photo, max mode | 40/40, ~1.6 s |
| Same photo without tiling | 31/40 (tiny faces missed) |
| Live frame, 1 face, anti-spoof ON | ~75 ms GPU (was ~300 ms before per-shape sessions) |
| Live frame, 28 faces, anti-spoof ON / OFF | ~140 ms / ~120 ms GPU |
| Live throughput on the PC, 1 face: WebSocket vs HTTP | ~13 vs ~10.6 frames/s |
| Live through the Cloudflare tunnel, 1 face: WebSocket vs HTTP | ~2.5 vs ~1.5 frames/s (network-bound) |
| Same person: close portrait vs distant full-body photo | cosine 0.53 (threshold 0.36) |
| Real selfie / far photo (anti-spoof) | real score 0.77 / 0.84 → marked |
| Phone replay / printed card (simulated) | real score ≤ 0.02 → blocked |

Numbers are with nothing else using the GPU; run one live session at a time.

---

## Project structure

```
tech-trials/
├── academics/            # Classes, students, subjects, exams, attendance, timetable
├── accounts/             # Users, roles, login portals
├── aiattendance/         # AI attendance
│   ├── views.py          #   browser-engine pages + APIs (existing)
│   ├── gpu_views.py      #   NEW: GPU page, enrollment, recognition proxy, anti-spoof enforcement
│   ├── consumers.py      #   NEW: live WebSocket (browser ⇄ Django ⇄ GPU server)
│   ├── routing.py        #   NEW: WebSocket URL
│   ├── services.py       #   attendance saving, embedding helpers
│   └── urls.py
├── activity/             # Activity audit logging
├── hr/                   # HR and payroll
├── dps_ravi/             # Project settings, URLs, static files
│   ├── asgi.py           #   HTTP + WebSocket (when Channels is installed)
│   ├── ws_security.py    #   NEW: same-origin check for WebSockets
│   └── static/ai/
│       ├── js/           #   browser models + NEW gpu_attendance.js (live, snap, tracker, HUD)
│       └── models/       #   browser ONNX models (YuNet, MobileFaceNet, MiniFASNet V2)
├── gpu_server/           # NEW: local GPU face service
│   ├── app.py            #   FastAPI: /health, /analyze, /embed, WebSocket /ws/live
│   ├── face_engine.py    #   detectors, fusion, recognition, anti-spoof, phone detector
│   ├── setup_models.py   #   downloads models + FP16 copies
│   ├── requirements.txt
│   ├── run_server.ps1
│   └── README.md
├── templates/
│   └── aiattendance/ai_gpu.html   # NEW: GPU AI Attendance page
├── scripts/
│   ├── verify_ai_models.py
│   └── seed_demo_data.py          # NEW: demo classes, students, timetable, exams, results, attendance
├── fixtures/
├── create_dummy_data.py
├── manage.py
├── requirements.txt
├── requirements-live.txt          # NEW: Channels + Daphne + websockets (live WebSocket, local only)
└── vercel.json
```

---

## New URLs and API endpoints

| URL | Method | Purpose |
|-----|--------|---------|
| `/teacher/ai-attendance/gpu/` | GET | GPU AI Attendance page |
| `/api/ai/gpu/health/` | GET | GPU server status (GPU name, models) |
| `/api/ai/gpu/class/<class_id>/` | GET | Roster with GPU enrollment counts + subjects |
| `/api/ai/gpu/enroll/` | POST | Enroll a student (`student_id`, `images[]`, `use_profile`, `source`) |
| `/api/ai/gpu/enroll/<student_id>/delete/` | POST | Remove a student's GPU enrollments |
| `/api/ai/gpu/recognize/` | POST | Recognize faces in 1–12 images (`class_id`, `images[]`, `mode`, `tiles`, `spoof`, `threshold`) |
| `/api/ai/attendance/save/` | POST | Save statuses (existing; now accepts `meta.partial` for live auto-saves) |
| `/ws/ai/gpu/live/` | WebSocket | Live frames: text `{"type":"config","class_id","mode","tiles","spoof","threshold"}`, then binary frames (4-byte big-endian seq + JPEG). Replies: `ready`, `result` (same shape as `/api/ai/gpu/recognize/` plus `seq`), `error` |

GPU server (local only, called by Django): `GET /health`, `POST /analyze`, `POST /embed`, WebSocket `/ws/live`.

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| "GPU server not reachable" on the page | Start `gpu_server\run_server.ps1`; check http://127.0.0.1:8001/health |
| `CUDAExecutionProvider` missing | Use `onnxruntime-gpu==1.23.2` with torch `cu126` (newer onnxruntime-gpu needs CUDA 13 DLLs) |
| Camera does not start | Use Chrome/Edge on `http://localhost:8000` or an HTTPS link; allow camera permission |
| Page shows old behaviour after an update | Hard refresh: **Ctrl+F5** |
| Login fails through a tunnel (CSRF error) | Start Django with `CSRF_EXTRA_ORIGINS=https://*.trycloudflare.com` |
| "No GPU face enrollments for this class" | Enroll students in the Enrollment tab first |
| Two students get the same name | They share the same enrollment photo — clear one and re-enroll with the right photo |
| Live is slow | Only one live session at a time; close other GPU-heavy apps; use `Fast` quality |
| Info line says `GPU engine (HTTP)` | Install `requirements-live.txt` and restart Django; the console must say `Starting ASGI/Daphne` |
| Phone/photo still marked | Make sure **Anti-spoof** is ON; keep the camera reasonably close so faces are ≥32 px |
| `pip` fails with "from versions: none" | Slow PyPI — retry with `--timeout 120 --retries 8` |

---

## Security notes

- Model files, virtual environments and the SQLite database are **not** committed (see `.gitignore`).
- Demo passwords (`teacher123`, `student123`, …) are for local testing only.
- Set `SECRET_KEY`, `EMAIL_HOST_USER` and `EMAIL_HOST_PASSWORD` through environment variables in any shared or production deployment.
- A tunnel link is public while it runs — stop it after testing and don't share it.
- AI attendance is an aid, not a guarantee: no face-recognition or anti-spoof system is 100% accurate, so the teacher review step before saving matters.
