"""GPU face engine: YOLO-face + SCRFD ensemble detection, ArcFace R100 embeddings, MiniFASNet anti-spoof.

All models are ONNX and run on onnxruntime-gpu (CUDA). Torch is imported first only so its bundled
CUDA/cuDNN DLLs are on the search path for onnxruntime.
"""
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor

try:  # make torch's CUDA/cuDNN DLLs visible to onnxruntime on Windows
    import torch  # noqa: F401
except Exception:  # pragma: no cover
    torch = None

import cv2
import numpy as np
import onnxruntime as ort
from ensemble_boxes import weighted_boxes_fusion

if hasattr(ort, "preload_dlls"):
    try:
        ort.preload_dlls()
    except Exception:
        pass

MODELS_DIR = os.environ.get("FACE_MODELS_DIR", os.path.join(os.path.dirname(__file__), "models"))
YOLO_FILE = os.environ.get("FACE_YOLO_MODEL", "yolov12l-face.onnx")
def _prefer_fp16(name):
    """Use the FP16 copy (tensor cores, ~2x faster, identical results in our tests) when present."""
    fp16 = name.replace(".onnx", "_fp16.onnx")
    return fp16 if os.path.exists(os.path.join(MODELS_DIR, fp16)) else name


SCRFD_FILE = os.environ.get("FACE_SCRFD_MODEL", _prefer_fp16("scrfd_10g_bnkps.onnx"))
ARCFACE_FILE = os.environ.get("FACE_REC_MODEL", _prefer_fp16("glintr100.onnx"))
SPOOF_FILE = os.environ.get("FACE_SPOOF_MODEL", "minifasnet_v2.onnx")
SPOOF2_FILE = os.environ.get("FACE_SPOOF2_MODEL", "minifasnet_v1se.onnx")
# Silent-Face anti-spoofing is only reliable on reasonably large faces (it looks at screen/paper edges,
# moire and texture around the face). Smaller faces are reported as "not checked".
# 32 px face x 2.7 crop ~= 86 px >= the 80 px model input, so no upscaling is needed
SPOOF_MIN_FACE = int(os.environ.get("FACE_SPOOF_MIN_FACE", 32))
# COCO object detector used to find phones / screens held up to the camera
SCREEN_MODEL = os.environ.get("FACE_SCREEN_MODEL", "yolo11s.pt")
SCREEN_CLASSES = {62: "tv", 63: "laptop", 67: "cell phone"}

MODEL_VERSION = "glintr100-gpu-v1"

ARCFACE_DST = np.array(
    [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]],
    dtype=np.float32,
)


# ───────────────────────────── helpers ─────────────────────────────

def _session(name):
    path = os.path.join(MODELS_DIR, name)
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.log_severity_level = 3  # SCRFD's dynamic shapes trigger harmless shape-mismatch warnings
    providers = []
    if "CUDAExecutionProvider" in ort.get_available_providers():
        providers.append(("CUDAExecutionProvider", {"device_id": 0, "cudnn_conv_algo_search": "HEURISTIC"}))
    providers.append("CPUExecutionProvider")
    return ort.InferenceSession(path, sess_options=opts, providers=providers)


class ShapeSessions:
    """One ONNX Runtime session per input shape.

    On the CUDA provider a session that sees a new input shape re-plans its kernels and memory, which costs
    ~100 ms. Live mode alternates shapes on every frame (SCRFD at 640 and 1280, ArcFace/MiniFAS batch sizes),
    so a single session paid that cost several times per frame. A session that only ever sees one shape
    never does. Sessions are created on first use of a shape; warmup creates the ones live mode needs.
    """

    def __init__(self, filename):
        self.filename = filename
        self._first = _session(filename)
        self._by_shape = {}
        self._lock = threading.Lock()
        inp = self._first.get_inputs()[0]
        self.input_name = inp.name
        self.dynamic = any(not isinstance(d, int) for d in inp.shape)

    def get_inputs(self):
        return self._first.get_inputs()

    def get_outputs(self):
        return self._first.get_outputs()

    def get_providers(self):
        return self._first.get_providers()

    def get_provider_options(self):
        return self._first.get_provider_options()

    def _for(self, shape):
        if not self.dynamic:
            return self._first
        sess = self._by_shape.get(shape)
        if sess is None:
            with self._lock:
                sess = self._by_shape.get(shape)
                if sess is None:
                    sess = self._first if not self._by_shape else _session(self.filename)
                    self._by_shape[shape] = sess
        return sess

    def run(self, output_names, feeds):
        return self._for(tuple(feeds[self.input_name].shape)).run(output_names, feeds)


def nms(boxes, scores, iou_thr=0.4):
    if len(boxes) == 0:
        return np.zeros((0,), dtype=np.int64)
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1).clip(0) * (y2 - y1).clip(0)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = (xx2 - xx1).clip(0) * (yy2 - yy1).clip(0)
        iou = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][iou <= iou_thr]
    return np.array(keep, dtype=np.int64)


def iou_matrix(a, b):
    if len(a) == 0 or len(b) == 0:
        return np.zeros((len(a), len(b)), dtype=np.float32)
    x1 = np.maximum(a[:, None, 0], b[None, :, 0])
    y1 = np.maximum(a[:, None, 1], b[None, :, 1])
    x2 = np.minimum(a[:, None, 2], b[None, :, 2])
    y2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = (x2 - x1).clip(0) * (y2 - y1).clip(0)
    aa = ((a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1]))[:, None]
    bb = ((b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1]))[None, :]
    return inter / (aa + bb - inter + 1e-9)


def _empty():
    return np.zeros((0, 4), np.float32), np.zeros((0,), np.float32), np.zeros((0, 5, 2), np.float32)


# ───────────────────────────── detectors ─────────────────────────────

class SCRFD:
    """InsightFace SCRFD (10G, with 5 keypoints)."""

    def __init__(self, filename):
        self.sess = ShapeSessions(filename)
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        self.fixed = inp.shape[2] if isinstance(inp.shape[2], int) else None
        outs = self.sess.get_outputs()
        self.output_names = [o.name for o in outs]
        self.batched = len(outs[0].shape) == 3
        n = len(outs)
        self.fmc = 3 if n in (6, 9) else 5
        self.strides = [8, 16, 32] if self.fmc == 3 else [8, 16, 32, 64, 128]
        self.use_kps = n in (9, 15)
        self.num_anchors = 2 if self.fmc == 3 else 1
        self._centers = {}

    def _anchor_centers(self, fh, fw, stride):
        key = (fh, fw, stride)
        if key not in self._centers:
            c = np.stack(np.mgrid[:fh, :fw][::-1], axis=-1).astype(np.float32)
            c = (c * stride).reshape(-1, 2)
            if self.num_anchors > 1:
                c = np.stack([c] * self.num_anchors, axis=1).reshape(-1, 2)
            self._centers[key] = c
        return self._centers[key]

    def detect(self, img, size=640, thresh=0.4):
        if self.fixed:
            size = self.fixed
        h, w = img.shape[:2]
        if h / w > 1:
            nh, nw = size, max(1, int(size * w / h))
        else:
            nw, nh = size, max(1, int(size * h / w))
        scale = nh / h
        canvas = np.zeros((size, size, 3), np.uint8)
        canvas[:nh, :nw] = cv2.resize(img, (nw, nh))
        blob = cv2.dnn.blobFromImage(canvas, 1.0 / 128, (size, size), (127.5, 127.5, 127.5), swapRB=True)
        outs = self.sess.run(self.output_names, {self.input_name: blob})

        all_b, all_s, all_k = [], [], []
        for i, stride in enumerate(self.strides):
            sc = outs[i]
            bb = outs[i + self.fmc] * stride
            kp = outs[i + 2 * self.fmc] * stride if self.use_kps else None
            if self.batched:
                sc, bb = sc[0], bb[0]
                kp = kp[0] if kp is not None else None
            fh, fw = size // stride, size // stride
            centers = self._anchor_centers(fh, fw, stride)
            pos = np.where(sc.reshape(-1) >= thresh)[0]
            if not len(pos):
                continue
            c = centers[pos]
            b = bb[pos]
            boxes = np.stack([c[:, 0] - b[:, 0], c[:, 1] - b[:, 1], c[:, 0] + b[:, 2], c[:, 1] + b[:, 3]], -1)
            all_b.append(boxes)
            all_s.append(sc.reshape(-1)[pos])
            if kp is not None:
                k = kp[pos].reshape(-1, 5, 2) + c[:, None, :]
                all_k.append(k)
            else:
                all_k.append(np.zeros((len(pos), 5, 2), np.float32))
        if not all_b:
            return _empty()
        boxes = np.concatenate(all_b) / scale
        scores = np.concatenate(all_s)
        kps = np.concatenate(all_k) / scale
        keep = nms(boxes, scores, 0.4)
        return boxes[keep].astype(np.float32), scores[keep].astype(np.float32), kps[keep].astype(np.float32)


class YOLOFace:
    """Ultralytics YOLO face model exported to ONNX (1 class, optional 5 keypoints)."""

    def __init__(self, filename):
        self.sess = _session(filename)
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        self.size = inp.shape[2] if isinstance(inp.shape[2], int) else 640
        self.out_shape = self.sess.get_outputs()[0].shape

    def detect(self, img, thresh=0.25):
        s = self.size
        h, w = img.shape[:2]
        r = min(s / h, s / w)
        nw, nh = int(round(w * r)), int(round(h * r))
        px, py = (s - nw) / 2, (s - nh) / 2
        canvas = np.full((s, s, 3), 114, np.uint8)
        left, top = int(round(px - 0.1)), int(round(py - 0.1))
        canvas[top:top + nh, left:left + nw] = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        blob = cv2.dnn.blobFromImage(canvas, 1.0 / 255, (s, s), (0, 0, 0), swapRB=True)
        out = self.sess.run(None, {self.input_name: blob})[0][0]
        if out.shape[0] < out.shape[1]:
            out = out.T  # -> (N, C)
        n, c = out.shape
        if c == 6 and n <= 1000:  # end-to-end export: x1,y1,x2,y2,score,cls
            boxes, scores = out[:, :4].copy(), out[:, 4]
            kps = np.zeros((n, 5, 2), np.float32)
            has_kps = False
        else:
            cx, cy, bw, bh = out[:, 0], out[:, 1], out[:, 2], out[:, 3]
            boxes = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], -1)
            extra = c - 4
            if extra in (1 + 15, 1 + 10):
                scores = out[:, 4]
                kraw = out[:, 5:]
                kps = kraw.reshape(n, 5, 3)[:, :, :2] if extra == 16 else kraw.reshape(n, 5, 2)
                has_kps = True
            else:
                scores = out[:, 4:].max(axis=1)
                kps = np.zeros((n, 5, 2), np.float32)
                has_kps = False
        m = scores >= thresh
        boxes, scores, kps = boxes[m], scores[m], kps[m]
        if not len(boxes):
            return _empty() + (has_kps,)
        boxes[:, [0, 2]] -= left
        boxes[:, [1, 3]] -= top
        boxes /= r
        kps = kps.copy()
        kps[:, :, 0] = (kps[:, :, 0] - left) / r
        kps[:, :, 1] = (kps[:, :, 1] - top) / r
        keep = nms(boxes, scores, 0.45)
        return boxes[keep].astype(np.float32), scores[keep].astype(np.float32), kps[keep].astype(np.float32), has_kps


# ───────────────────────────── recognition / spoof ─────────────────────────────

class ArcFace:
    BUCKETS = (2, 8, 16, 32, 64)

    def __init__(self, filename):
        self.sess = ShapeSessions(filename)
        inp = self.sess.get_inputs()[0]
        self.input_name = inp.name
        self.dynamic_batch = not isinstance(inp.shape[0], int)
        # InsightFace glintr100 / w600k_r50 expect (x - 127.5) / 127.5 on RGB input
        self.mean = float(os.environ.get("FACE_REC_MEAN", 127.5))
        self.std = float(os.environ.get("FACE_REC_STD", 127.5))

    def embed(self, faces112, flip=True):
        """faces112: list of aligned BGR 112x112 crops -> (N, 512) L2-normalized (optional flip-TTA)."""
        if not faces112:
            return np.zeros((0, 512), np.float32)
        imgs = list(faces112) + ([cv2.flip(f, 1) for f in faces112] if flip else [])
        blob = cv2.dnn.blobFromImages(imgs, 1.0 / self.std, (112, 112), (self.mean,) * 3, swapRB=True)
        if self.dynamic_batch:
            feats = []
            for i in range(0, len(blob), 64):
                chunk = blob[i:i + 64]
                real = len(chunk)
                bucket = next(b for b in self.BUCKETS if b >= real)  # fixed shapes -> no cuDNN re-tuning
                if bucket > real:
                    chunk = np.concatenate([chunk, np.zeros((bucket - real,) + chunk.shape[1:], chunk.dtype)])
                feats.append(self.sess.run(None, {self.input_name: chunk})[0][:real])
            feats = np.concatenate(feats)
        else:
            feats = np.concatenate([self.sess.run(None, {self.input_name: blob[i:i + 1]})[0] for i in range(len(blob))])
        n = len(faces112)
        if flip:
            feats = feats[:n] + feats[n:]
        feats /= np.linalg.norm(feats, axis=1, keepdims=True) + 1e-9
        return feats.astype(np.float32)


class MiniFAS:
    BUCKETS = (1, 4, 8, 16, 32, 64)

    def __init__(self, filename, scale=2.7):
        self.sess = ShapeSessions(filename)
        self.input_name = self.sess.get_inputs()[0].name
        self.scale = scale

    def p_real_batch(self, img, boxes):
        """P(real) for many faces in one GPU call (batch padded to a fixed size, see ShapeSessions)."""
        if not boxes:
            return []
        blob = np.concatenate([self._crop(img, b) for b in boxes]).astype(np.float32)
        if self.sess.dynamic:
            out = []
            for i in range(0, len(blob), 64):
                chunk = blob[i:i + 64]
                real = len(chunk)
                bucket = next(b for b in self.BUCKETS if b >= real)
                if bucket > real:
                    chunk = np.concatenate([chunk, np.zeros((bucket - real,) + chunk.shape[1:], chunk.dtype)])
                out.append(self.sess.run(None, {self.input_name: chunk})[0][:real])
            logits = np.concatenate(out)
        else:
            logits = np.concatenate([self.sess.run(None, {self.input_name: blob[i:i + 1]})[0] for i in range(len(blob))])
        e = np.exp(logits - logits.max(axis=1, keepdims=True))
        return list(e[:, 1] / e.sum(axis=1))

    def _crop(self, img, box):
        H, W = img.shape[:2]
        x1, y1, x2, y2 = box
        w, h = max(1.0, x2 - x1), max(1.0, y2 - y1)
        scale = min((H - 1) / h, (W - 1) / w, self.scale)
        nw, nh = w * scale, h * scale
        cx, cy = x1 + w / 2, y1 + h / 2
        a1, b1 = max(0, int(round(cx - nw / 2))), max(0, int(round(cy - nh / 2)))
        a2, b2 = min(W - 1, int(round(cx + nw / 2))), min(H - 1, int(round(cy + nh / 2)))
        crop = cv2.resize(img[b1:b2 + 1, a1:a2 + 1], (80, 80))
        return crop.transpose(2, 0, 1)[None]  # BGR raw 0-255

    def p_real(self, img, box):
        return float(self.p_real_batch(img, [box])[0])


class ScreenDetector:
    """Ultralytics YOLO11 (COCO) on the GPU: boxes of phones, laptops and monitors in the frame."""

    def __init__(self, filename):
        from ultralytics import YOLO
        self.model = YOLO(os.path.join(MODELS_DIR, filename))
        self.device = 0 if torch is not None and torch.cuda.is_available() else "cpu"

    def detect(self, img, conf=0.25):
        r = self.model.predict(img, imgsz=640, conf=conf, classes=list(SCREEN_CLASSES), device=self.device,
                               verbose=False)[0]
        if r.boxes is None or not len(r.boxes):
            return []
        return [(b.tolist(), SCREEN_CLASSES.get(int(c), "screen"), float(sc))
                for b, c, sc in zip(r.boxes.xyxy.cpu().numpy(), r.boxes.cls.cpu().numpy(), r.boxes.conf.cpu().numpy())]


def align(img, kps):
    M, _ = cv2.estimateAffinePartial2D(kps.astype(np.float32), ARCFACE_DST, method=cv2.LMEDS)
    if M is None:
        return None
    return cv2.warpAffine(img, M, (112, 112), borderValue=0.0)


def crop_align(img, box):
    """Fallback when no landmarks: square crop around the box resized to 112."""
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    side = max(x2 - x1, y2 - y1) * 1.1
    src = np.array([[cx - side / 2, cy - side / 2], [cx + side / 2, cy - side / 2], [cx - side / 2, cy + side / 2]], np.float32)
    dst = np.array([[0, 0], [112, 0], [0, 112]], np.float32)
    return cv2.warpAffine(img, cv2.getAffineTransform(src, dst), (112, 112))


def blur_score(face112):
    return float(cv2.Laplacian(cv2.cvtColor(face112, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())


# ───────────────────────────── engine ─────────────────────────────

class FaceEngine:
    def __init__(self):
        t = time.time()
        self.scrfd = SCRFD(SCRFD_FILE)
        self.yolo = YOLOFace(YOLO_FILE)
        self.arcface = ArcFace(ARCFACE_FILE)
        # Silent-Face ensemble: MiniFASNetV2 on a 2.7x crop + MiniFASNetV1SE on a 4.0x crop, probabilities averaged
        self.spoof_models = [MiniFAS(f, sc) for f, sc in ((SPOOF_FILE, 2.7), (SPOOF2_FILE, 4.0))
                             if os.path.exists(os.path.join(MODELS_DIR, f))]
        self.spoof = self.spoof_models[0] if self.spoof_models else None
        self.screens = None
        if os.path.exists(os.path.join(MODELS_DIR, SCREEN_MODEL)):
            try:
                self.screens = ScreenDetector(SCREEN_MODEL)
            except Exception as exc:  # pragma: no cover
                print("screen detector disabled:", exc, flush=True)
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=2)  # YOLO and SCRFD run concurrently on the GPU
        self.side = ThreadPoolExecutor(max_workers=2)  # phone detector + anti-spoof, overlapped with detection/ArcFace
        self.load_seconds = round(time.time() - t, 2)
        self._warmup()

    def info(self):
        return {
            "providers": self.scrfd.sess.get_providers(),
            "gpu": torch.cuda.get_device_name(0) if torch is not None and torch.cuda.is_available() else None,
            "models": {"yolo": YOLO_FILE, "scrfd": SCRFD_FILE, "recognition": ARCFACE_FILE,
                       "spoof": [m_ for m_, ok in ((SPOOF_FILE, True), (SPOOF2_FILE, len(self.spoof_models) > 1)) if ok]
                       if self.spoof else None,
                       "screen_detector": SCREEN_MODEL if self.screens else None},
            "model_version": MODEL_VERSION,
            "load_seconds": self.load_seconds,
        }

    def _warmup(self):
        dummy = np.zeros((720, 1280, 3), np.uint8)
        self.scrfd.detect(dummy, 640)
        self.scrfd.detect(dummy, 1280)
        self.scrfd.detect(dummy[:640, :640], 640)
        self.scrfd.detect(dummy[:200, :200], 320)
        self.yolo.detect(dummy)
        big = np.zeros((2160, 3840, 3), np.uint8)
        for _ in range(2):  # initialise CUDA/cuDNN handles in the worker threads too
            self.detect(big, True, True, True, "max")
        for b in ArcFace.BUCKETS:
            self.arcface.embed([np.zeros((112, 112, 3), np.uint8)] * (b // 2))
        for m in self.spoof_models:
            for b in MiniFAS.BUCKETS:
                m.p_real_batch(dummy, [(500, 200, 700, 400)] * b)
        if self.screens:
            self.screens.detect(dummy)
        # CUDA sets up per-thread state on a thread's first GPU call (~0.4 s): do it now in the side-pool threads
        face = [(500, 200, 700, 400)]
        barrier = threading.Barrier(2)

        def warm_side():
            barrier.wait()  # both side threads busy at once -> each one gets warmed
            for m in self.spoof_models:
                for b in MiniFAS.BUCKETS:
                    m.p_real_batch(dummy, face * b)
            if self.screens:
                self.screens.detect(dummy)

        for f in [self.side.submit(warm_side) for _ in range(2)]:
            f.result()

    # ── detection ──
    @staticmethod
    def _tiles(H, W):
        short = min(H, W)
        if max(H, W) <= 1000:
            return []
        T = int(max(640, short / 3))
        step = int(T * 0.75)
        xs = list(range(0, max(1, W - T), step)) + [max(0, W - T)]
        ys = list(range(0, max(1, H - T), step)) + [max(0, H - T)]
        return sorted({(x, y, min(T, W), min(T, H)) for x in xs for y in ys})

    def detect(self, img, use_tiles=True, use_yolo=True, use_scrfd=True, mode="balanced"):
        """mode='balanced': YOLO on the full image, SCRFD on full image + tiles.
        mode='max': both detectors on every tile as well (slower, highest recall)."""
        H, W = img.shape[:2]
        if mode == "live":  # real-time video: one SCRFD pass on the whole frame
            use_tiles, use_yolo, use_scrfd = False, False, True
        regions = [(0, 0, W, H, True)]
        if use_tiles:
            regions += [(x, y, tw, th, False) for (x, y, tw, th) in self._tiles(H, W)]

        def scrfd_jobs():
            out = []
            if mode == "live":
                # 640 catches faces close to the camera (big faces), 1280 catches small/far ones
                out = [(0, 0, W, H, True, "scrfd") + self.scrfd.detect(img, 640)]
                if max(H, W) > 700 and not self.scrfd.fixed:
                    out.append((0, 0, W, H, True, "scrfd") + self.scrfd.detect(img, 1280))
                return out
            for (x, y, tw, th, full) in regions:
                crop = img[y:y + th, x:x + tw]
                out.append((x, y, tw, th, full, "scrfd") + self.scrfd.detect(crop, 640))
                if full and max(H, W) > 700 and not self.scrfd.fixed:
                    out.append((x, y, tw, th, full, "scrfd") + self.scrfd.detect(crop, 1280))
            return out

        def yolo_jobs():
            out = []
            for (x, y, tw, th, full) in regions:
                if not full and mode != "max":
                    continue
                b, s, k, _ = self.yolo.detect(img[y:y + th, x:x + tw])
                out.append((x, y, tw, th, full, "yolo", b, s, k))
            return out

        futures = []
        if use_scrfd:
            futures.append(self.pool.submit(scrfd_jobs))
        if use_yolo:
            futures.append(self.pool.submit(yolo_jobs))
        runs = [r for f in futures for r in f.result()]

        per_model = {"scrfd": ([], [], []), "yolo": ([], [], [])}
        for (x, y, tw, th, full, name, b, s, k) in runs:
            if True:
                if not len(b):
                    continue
                b = b.copy()
                k = k.copy()
                b[:, [0, 2]] += x
                b[:, [1, 3]] += y
                k[:, :, 0] += x
                k[:, :, 1] += y
                if not full:  # drop faces cut by an inner tile edge
                    m = np.ones(len(b), bool)
                    if x > 0:
                        m &= b[:, 0] > x + 3
                    if y > 0:
                        m &= b[:, 1] > y + 3
                    if x + tw < W:
                        m &= b[:, 2] < x + tw - 3
                    if y + th < H:
                        m &= b[:, 3] < y + th - 3
                    b, s, k = b[m], s[m], k[m]
                per_model[name][0].append(b)
                per_model[name][1].append(s)
                per_model[name][2].append(k)

        merged = {}
        for name, (bl, sl, kl) in per_model.items():
            if bl:
                b, s, k = np.concatenate(bl), np.concatenate(sl), np.concatenate(kl)
                keep = nms(b, s, 0.45)
                merged[name] = (b[keep], s[keep], k[keep])
            else:
                merged[name] = _empty()

        names = [n for n in ("scrfd", "yolo") if (n == "scrfd" and use_scrfd) or (n == "yolo" and use_yolo)]
        norm = np.array([W, H, W, H], np.float32)
        boxes_list = [np.clip(merged[n][0] / norm, 0, 1).tolist() for n in names]
        scores_list = [merged[n][1].tolist() for n in names]
        labels_list = [[0] * len(merged[n][1]) for n in names]
        if not any(len(s) for s in scores_list):
            return []
        fb, fs, _ = weighted_boxes_fusion(boxes_list, scores_list, labels_list, iou_thr=0.45,
                                          skip_box_thr=0.2, conf_type="max")
        fb = np.array(fb, np.float32) * norm
        fs = np.array(fs, np.float32)

        sb, ss, sk = merged["scrfd"]
        yb, ys_, yk = merged["yolo"]
        iou_s = iou_matrix(fb, sb)
        iou_y = iou_matrix(fb, yb)
        faces = []
        for i in range(len(fb)):
            bw, bh = fb[i, 2] - fb[i, 0], fb[i, 3] - fb[i, 1]
            if min(bw, bh) < 10:
                continue
            sources, kps = [], None
            if len(sb) and iou_s[i].max() > 0.3:
                j = int(iou_s[i].argmax())
                sources.append({"model": "scrfd", "score": float(ss[j])})
                kps = sk[j]
            if len(yb) and iou_y[i].max() > 0.3:
                j = int(iou_y[i].argmax())
                sources.append({"model": "yolo", "score": float(ys_[j])})
                if kps is None and np.any(yk[j]):
                    kps = yk[j]
            # one confident detector is enough; two agreeing detectors may each be less sure
            agree = len(sources) >= 2 and min(s["score"] for s in sources) >= 0.25
            if not (fs[i] >= 0.5 or agree):
                continue
            if kps is None:
                kps = self._refine_kps(img, fb[i])
            faces.append({"box": fb[i], "score": float(fs[i]), "kps": kps, "sources": sources})
        faces.sort(key=lambda f: (f["box"][1], f["box"][0]))
        return faces

    def _refine_kps(self, img, box):
        H, W = img.shape[:2]
        x1, y1, x2, y2 = box
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        side = max(x2 - x1, y2 - y1) * 1.8
        a1, b1 = int(max(0, cx - side / 2)), int(max(0, cy - side / 2))
        a2, b2 = int(min(W, cx + side / 2)), int(min(H, cy + side / 2))
        crop = img[b1:b2, a1:a2]
        if crop.size == 0:
            return None
        b, s, k = self.scrfd.detect(crop, 320, thresh=0.2)
        if not len(b):
            return None
        k = k[int(s.argmax())].copy()
        k[:, 0] += a1
        k[:, 1] += b1
        return k

    # ── full pipeline ──
    def analyze(self, img, use_tiles=True, use_yolo=True, use_scrfd=True, embed=True, spoof=False, mode="balanced"):
        t0 = time.time()
        with self.lock:
            # the phone/screen detector does not need the faces: it runs on the GPU while faces are detected
            screens_job = self.side.submit(self.screens.detect, img) if (spoof and self.screens) else None
            faces = self.detect(img, use_tiles, use_yolo, use_scrfd, mode)
            t1 = time.time()
            crops = []
            for f in faces:
                crop = align(img, f["kps"]) if f["kps"] is not None else None
                f["aligned"] = crop is not None
                crops.append(crop if crop is not None else crop_align(img, f["box"]))
            spoof_job = None
            if spoof and self.spoof_models and faces:  # anti-spoof models run while ArcFace embeds
                check = [f for f in faces if min(f["box"][2] - f["box"][0], f["box"][3] - f["box"][1]) >= SPOOF_MIN_FACE]
                if check:
                    spoof_job = (check, self.side.submit(
                        lambda boxes: np.mean([m.p_real_batch(img, boxes) for m in self.spoof_models], axis=0),
                        [f["box"] for f in check]))
            feats = self.arcface.embed(crops, flip=(mode != "live")) if (embed and crops) else None
            screens = screens_job.result() if screens_job else []
            if spoof and self.screens and faces:
                # a face inside a phone / laptop / monitor in the frame is a replay attack, whatever its size
                for f in faces:
                    x1, y1, x2, y2 = f["box"]
                    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                    for (sx1, sy1, sx2, sy2), label, sc in screens:
                        pad = 0.05 * max(sx2 - sx1, sy2 - sy1)
                        inside = sx1 - pad <= cx <= sx2 + pad and sy1 - pad <= cy <= sy2 + pad
                        # the screen must be bigger than the face (a person's own head can overlap a monitor behind them)
                        smaller = (x2 - x1) * (y2 - y1) < 0.6 * (sx2 - sx1) * (sy2 - sy1)
                        if inside and smaller and (label == "cell phone" or (x2 - x1) < 0.5 * (sx2 - sx1)):
                            f["screen"] = {"label": label, "score": round(sc, 3),
                                           "box": [round(sx1, 1), round(sy1, 1), round(sx2, 1), round(sy2, 1)]}
                            break
            if spoof_job:
                check, job = spoof_job
                for f, pr in zip(check, job.result()):
                    f["p_real"] = round(float(pr), 4)
            for f in faces:
                if f.get("screen"):
                    f["p_real"] = 0.0  # shown on a phone / screen
            t2 = time.time()
        out = []
        for i, f in enumerate(faces):
            x1, y1, x2, y2 = [float(v) for v in f["box"]]
            item = {
                "box": [round(x1, 1), round(y1, 1), round(x2, 1), round(y2, 1)],
                "score": round(f["score"], 4),
                "size": round(min(x2 - x1, y2 - y1), 1),
                "sources": f["sources"],
                "aligned": f["aligned"],
                "blur": round(blur_score(crops[i]), 1),
            }
            if f["kps"] is not None:
                item["kps"] = [[round(float(a), 1), round(float(b), 1)] for a, b in f["kps"]]
            if "p_real" in f:
                item["p_real"] = f["p_real"]
            if f.get("screen"):
                item["screen"] = f["screen"]
            if feats is not None:
                item["embedding"] = [round(float(v), 6) for v in feats[i]]
            out.append(item)
        return {
            "width": int(img.shape[1]),
            "height": int(img.shape[0]),
            "faces": out,
            "timing_ms": {"detect": round((t1 - t0) * 1000, 1), "embed": round((t2 - t1) * 1000, 1),
                          "total": round((t2 - t0) * 1000, 1)},
        }
