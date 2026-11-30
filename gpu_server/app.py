"""Local GPU face service for tech-trials AI attendance.

Run:  venv\\Scripts\\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8001
Django calls it server-side (AI_GPU_SERVER_URL); the browser never talks to it directly.
"""
import base64
import time

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from face_engine import FaceEngine

app = FastAPI(title="tech-trials GPU face service")
engine: FaceEngine | None = None


@app.on_event("startup")
def _load():
    global engine
    engine = FaceEngine()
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


@app.post("/analyze")
async def analyze(req: AnalyzeRequest):
    """Batch: detect + embed every face in every image."""
    if not req.images:
        raise HTTPException(400, "images is empty")
    t = time.time()
    prepared = None
    if req.gallery is not None:
        prepared = _prepare(req.gallery)
        if req.gallery_id:
            if len(_GALLERIES) > 50:
                _GALLERIES.clear()
            _GALLERIES[req.gallery_id] = prepared
    elif req.gallery_id:
        if req.gallery_id not in _GALLERIES:
            raise HTTPException(409, "gallery_unknown")
        prepared = _GALLERIES[req.gallery_id]
    imgs = [_decode(b) for b in req.images]
    o = req.options
    results = []
    for img in imgs:
        results.append(await run_in_threadpool(engine.analyze, img, o.tiles, o.yolo, o.scrfd, o.embed, o.spoof,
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
        res = await run_in_threadpool(engine.analyze, img, False, True, True, True, False)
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
