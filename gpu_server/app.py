"""Local GPU face service for tech-trials AI attendance.

Run:  venv\\Scripts\\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8001
Django calls it server-side (AI_GPU_SERVER_URL); the browser never talks to it directly.
"""
import asyncio
import base64
import json
import struct
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from face_engine import FaceEngine

app = FastAPI(title="tech-trials GPU face service")
engine: FaceEngine | None = None
# All engine calls run on this one thread (the engine serialises GPU work anyway). CUDA/cuDNN set up per-thread
# state on a thread's first GPU call, so a fixed, pre-warmed thread avoids slow first frames on random threads.
_GPU_THREAD = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gpu")


async def on_gpu(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(_GPU_THREAD, fn, *args)


@app.on_event("startup")
def _load():
    global engine
    engine = _GPU_THREAD.submit(FaceEngine).result()  # models load and warm up on the GPU thread
    print("GPU face engine ready:", engine.info(), flush=True)


class Options(BaseModel):
    tiles: bool = True
    yolo: bool = True
    scrfd: bool = True
    spoof: bool = False
    embed: bool = True
    mode: str = "balanced"  # or "max"


class AnalyzeRequest(BaseModel):
    images: list[str] = Field(..., description="base64-encoded JPEG/PNG images")
    options: Options = Options()
    gallery: dict[str, list[list[float]]] | None = Field(None, description="student_id -> enrolled vectors")
    gallery_id: str | None = Field(None, description="cache key; send the gallery once, then only this id")
    threshold: float = 0.36
    review_threshold: float = 0.28
    return_embeddings: bool = False


_GALLERIES: dict[str, tuple] = {}


def _prepare(gallery):
    labels, vecs = [], []
    for sid, vs in gallery.items():
        for v in vs:
            labels.append(sid)
            vecs.append(v)
    if not vecs:
        return None
    G = np.asarray(vecs, np.float32)
    G /= np.linalg.norm(G, axis=1, keepdims=True) + 1e-9
    ids = sorted(set(labels))
    col = {sid: i for i, sid in enumerate(ids)}
    return ids, G, np.array([col[l] for l in labels])


def _match(results, prepared, thr, review_thr):
    """Per image: cosine similarity vs gallery, then one-to-one greedy assignment."""
    if prepared is None:
        return
    ids, G, lab_idx = prepared
    for res in results:
        faces = [f for f in res["faces"] if "embedding" in f]
        if not faces:
            continue
        E = np.asarray([f["embedding"] for f in faces], np.float32)
        raw = E @ G.T  # faces x vectors
        S = np.full((len(faces), len(ids)), -1.0, np.float32)
        for j in range(len(ids)):
            S[:, j] = raw[:, lab_idx == j].max(axis=1)
        for i, f in enumerate(faces):
            top = np.argsort(-S[i])[:3]
            f["candidates"] = [{"student_id": ids[j], "sim": round(float(S[i, j]), 4)} for j in top]
            f["match"] = None
        used_f, used_s = set(), set()
        for flat in np.argsort(-S, axis=None):
            i, j = divmod(int(flat), len(ids))
            if S[i, j] < review_thr:
                break
            if i in used_f or j in used_s:
                continue
            used_f.add(i)
            used_s.add(j)
            faces[i]["match"] = {"student_id": ids[j], "sim": round(float(S[i, j]), 4),
                                 "confident": bool(S[i, j] >= thr)}


class EmbedRequest(BaseModel):
    images: list[str]


def _decode(b64):
    try:
        if "," in b64[:100]:
            b64 = b64.split(",", 1)[1]
        arr = np.frombuffer(base64.b64decode(b64), np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)  # applies EXIF orientation
    except Exception:
        img = None
    if img is None:
        raise HTTPException(400, "Could not decode image")
    return img


@app.get("/health")
def health():
    if engine is None:
        raise HTTPException(503, "loading")
    return {"ok": True, **engine.info()}


def _cache_gallery(gallery_id, gallery):
    prepared = _prepare(gallery)
    if gallery_id:
        if len(_GALLERIES) > 50:
            _GALLERIES.clear()
        _GALLERIES[gallery_id] = prepared
    return prepared


@app.post("/analyze")
async def analyze(req: AnalyzeRequest):
    """Batch: detect + embed every face in every image."""
    if not req.images:
        raise HTTPException(400, "images is empty")
    t = time.time()
    prepared = None
    if req.gallery is not None:
        prepared = _cache_gallery(req.gallery_id, req.gallery)
    elif req.gallery_id:
        if req.gallery_id not in _GALLERIES:
            raise HTTPException(409, "gallery_unknown")
        prepared = _GALLERIES[req.gallery_id]
    imgs = [_decode(b) for b in req.images]
    o = req.options
    results = []
    for img in imgs:
        results.append(await on_gpu(engine.analyze, img, o.tiles, o.yolo, o.scrfd, o.embed, o.spoof,
                                                o.mode if o.mode in ("balanced", "max", "live") else "balanced"))
    if prepared is not None:
        _match(results, prepared, req.threshold, req.review_threshold)
    if not req.return_embeddings:
        for res in results:
            for f in res["faces"]:
                f.pop("embedding", None)
    return {"ok": True, "model_version": engine.info()["model_version"], "results": results,
            "total_ms": round((time.time() - t) * 1000, 1)}


@app.post("/embed")
async def embed(req: EmbedRequest):
    """Enrollment: the single best (largest, confident) face per image."""
    out = []
    for b in req.images:
        img = _decode(b)
        res = await on_gpu(engine.analyze, img, False, True, True, True, False)
        faces = [f for f in res["faces"] if f.get("embedding")]
        if not faces:
            out.append({"ok": False, "error": "No face found"})
            continue
        best = max(faces, key=lambda f: f["size"] * f["score"])
        warn = None
        if len(faces) > 1:
            warn = f"{len(faces)} faces in image; used the largest"
        if best["size"] < 80:
            warn = "Face is small; a closer photo gives better accuracy"
        out.append({"ok": True, "embedding": best["embedding"], "score": best["score"], "size": best["size"],
                    "blur": best["blur"], "box": best["box"], "faces": len(faces), "warning": warn})
    return {"ok": True, "model_version": engine.info()["model_version"], "results": out}


# ───────────────────────────── live video over WebSocket ─────────────────────────────
# One socket per live session. Control messages are JSON text; each frame is one binary message:
#   4-byte big-endian sequence number + JPEG bytes   (no base64, no HTTP request per frame)
# Replies are JSON text: {"type":"result","seq":n,"result":{...},"gpu_ms":..} or {"type":"error","seq":n,..}.
# Up to LIVE_PARALLEL frames of one socket are processed at once; results can arrive out of order (seq says which).
LIVE_PARALLEL = 2
LIVE_MAX_FRAME = 8 * 1024 * 1024


def _live_frame(jpeg, opts):
    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Could not decode frame")
    return engine.analyze(img, opts["tiles"], True, True, True, opts["spoof"], opts["mode"])


@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    await ws.accept()
    send_lock = asyncio.Lock()
    slots = asyncio.Semaphore(LIVE_PARALLEL)
    tasks: set[asyncio.Task] = set()
    cfg = {"prepared": None, "opts": None, "thr": 0.36, "review": 0.28}

    async def send(obj):
        async with send_lock:
            await ws.send_text(json.dumps(obj, separators=(",", ":")))

    async def process(seq, jpeg, prepared, opts, thr, review):
        t = time.time()
        try:
            res = await on_gpu(_live_frame, jpeg, opts)
            _match([res], prepared, thr, review)
            for f in res["faces"]:
                f.pop("embedding", None)
            await send({"type": "result", "seq": seq, "result": res, "gpu_ms": round((time.time() - t) * 1000, 1)})
        except WebSocketDisconnect:
            pass
        except Exception as exc:  # one bad frame must not end the session
            try:
                await send({"type": "error", "seq": seq, "error": str(exc)})
            except Exception:
                pass
        finally:
            slots.release()

    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            data = msg.get("bytes")
            if data is not None:
                if len(data) < 5 or len(data) > LIVE_MAX_FRAME:
                    await send({"type": "error", "seq": None, "error": "bad frame size"})
                    continue
                seq = struct.unpack(">I", data[:4])[0]
                if cfg["opts"] is None or cfg["prepared"] is None:
                    await send({"type": "error", "seq": seq, "error": "not configured"})
                    continue
                await slots.acquire()  # backpressure: never more than LIVE_PARALLEL frames on the GPU per socket
                task = asyncio.create_task(process(seq, data[4:], cfg["prepared"], cfg["opts"], cfg["thr"], cfg["review"]))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
                continue
            try:
                m = json.loads(msg.get("text") or "{}")
            except ValueError:
                await send({"type": "error", "seq": None, "error": "bad json"})
                continue
            kind = m.get("type")
            if kind == "ping":
                await send({"type": "pong", "t": m.get("t")})
                continue
            if kind == "gallery":
                prepared = _cache_gallery(m.get("gallery_id"), m.get("gallery") or {})
                if prepared is None:
                    await send({"type": "error", "seq": None, "error": "gallery is empty"})
                    continue
                cfg["prepared"] = prepared
                await send({"type": "configured", "gallery_id": m.get("gallery_id")})
                continue
            if kind == "config":
                o = m.get("options") or {}
                mode = o.get("mode")
                cfg["opts"] = {"tiles": bool(o.get("tiles", False)), "spoof": bool(o.get("spoof", True)),
                               "mode": mode if mode in ("balanced", "max", "live") else "live"}
                cfg["thr"] = float(m.get("threshold", 0.36))
                cfg["review"] = float(m.get("review_threshold", cfg["thr"] - 0.08))
                gid = m.get("gallery_id")
                if gid in _GALLERIES:
                    cfg["prepared"] = _GALLERIES[gid]
                    await send({"type": "configured", "gallery_id": gid})
                else:
                    cfg["prepared"] = None
                    await send({"type": "need_gallery", "gallery_id": gid})
                continue
            await send({"type": "error", "seq": None, "error": f"unknown message type {kind!r}"})
    except WebSocketDisconnect:
        pass
    finally:
        for task in list(tasks):
            task.cancel()
