# GPU face server (local, NVIDIA)

Local service used by **Teacher → GPU AI Attendance** (`/teacher/ai-attendance/gpu/`).
Django calls it server-side at `AI_GPU_SERVER_URL` (default `http://127.0.0.1:8001`); browsers never talk to it directly.
Full project guide: see the main [README](../README.md).

| Step | Model | File |
|------|-------|------|
| Detection 1 | SCRFD-10G with 5 landmarks (InsightFace antelopev2), FP16 | `scrfd_10g_bnkps_fp16.onnx` |
| Detection 2 | YOLOv12-L face (akanametov/yolo-face) | `yolov12l-face.onnx` |
| Fusion | Weighted Box Fusion + overlapping tiles for small/far faces | — |
| Recognition | ArcFace R100, Glint360K (InsightFace antelopev2), FP16, flip-TTA for photos | `glintr100_fp16.onnx` |
| Anti-spoof | MiniFASNet V2 (2.7x crop) + MiniFASNet V1SE (4.0x crop), averaged; faces >= 32 px | `minifasnet_v2.onnx`, `minifasnet_v1se.onnx` |
| Phone / screen | YOLO11s (COCO: cell phone, laptop, tv) — a face inside one is a spoof | `yolo11s.pt` |

Detection modes:
- **live** — SCRFD at 640 + 1280 on the whole frame, no flip-TTA (real-time video)
- **balanced** — YOLO on the full frame, SCRFD on the full frame + tiles (photos)
- **max** — both detectors on every tile (slowest, highest recall)

## Setup (once)

```powershell
cd gpu_server
py -3.11 -m venv venv
.\venv\Scripts\python.exe -m pip install torch==2.14.1 torchvision==0.29.1 --index-url https://download.pytorch.org/whl/cu126
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe setup_models.py
```

`setup_models.py` downloads the models from their GitHub releases into `models/` (~550 MB, not committed) and makes the FP16 copies.
onnxruntime-gpu 1.23.2 is pinned because it matches the CUDA 12 DLLs that ship with the torch cu126 wheel (no separate CUDA install needed).

## Run

```powershell
.\run_server.ps1
```

Health check: http://127.0.0.1:8001/health

## API

| Endpoint | Body | Returns |
|----------|------|---------|
| `GET /health` | — | GPU name, providers, loaded models |
| `POST /analyze` | `images` (base64), `options` {`mode`, `tiles`, `yolo`, `scrfd`, `spoof`, `embed`}, optional `gallery` / `gallery_id`, `threshold` | per image: faces with box, landmarks, score, `p_real`, `screen`, match + top-3 candidates |
| `POST /embed` | `images` (base64) | best face embedding per image (enrollment) |
| `WS /ws/live` | text `config` {`gallery_id`, `options`, `threshold`} / `gallery`, then binary frames: 4-byte big-endian seq + JPEG | `configured` or `need_gallery`; per frame `result` {`seq`, `result`, `gpu_ms`} or `error` |

The class gallery is cached by `gallery_id`, so live frames do not resend every enrolled vector.
Up to 2 frames per socket are processed at once (backpressure beyond that); results carry their `seq`.

Speed notes:
- **One session per input shape** (`ShapeSessions`): the CUDA provider spends ~100 ms whenever a session sees a new
  input shape. Live mode alternates SCRFD 640/1280 and varying batch sizes, so each shape gets its own session.
  ArcFace and MiniFAS batches are padded to fixed bucket sizes.
- The phone/screen detector runs while faces are detected, and MiniFAS while ArcFace embeds.
- All engine calls run on one pre-warmed GPU thread, so there is no slow first frame on a new thread.

## Measured on RTX 3060 (12 GB)

| Test | Result |
|------|--------|
| 4K synthetic class photo, 40 faces 20–200 px, balanced | 40/40 found, 0 false, ~1.05 s |
| same, max mode | 40/40, ~1.6 s |
| same, without tiling | 31/40 (tiny faces missed) |
| Live frame, 1 face, anti-spoof ON | ~75 ms (was ~300 ms with one shared session) |
| Live 1280x720 frame, 28 faces, anti-spoof ON / OFF | ~140 ms / ~120 ms |
| FP16 vs FP32 ArcFace | identical embeddings (agreement 1.0), ~2x faster at 20 faces |
| Same person: close portrait vs distant full-body photo | cosine 0.53 (threshold 0.36) |
| Anti-spoof: real faces / simulated phone and printed card | 0.77–1.0 / ≤ 0.02 |
