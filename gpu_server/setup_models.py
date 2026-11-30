"""Download every model the GPU face server needs into gpu_server/models and build the FP16 copies.

Run once (from the gpu_server folder, with its venv):
    venv\\Scripts\\python.exe setup_models.py

Sources (all public GitHub releases):
  * InsightFace antelopev2.zip  -> scrfd_10g_bnkps.onnx (detection), glintr100.onnx (recognition)
  * akanametov/yolo-face        -> yolov12l-face.onnx (second face detector)
  * yakhyo/face-anti-spoofing   -> minifasnet_v1se.onnx (anti-spoof, 4.0x crop)
  * ultralytics/assets          -> yolo11s.pt (phone / screen detector, COCO)
  * minifasnet_v2.onnx is copied from dps_ravi/static/ai/models (already in the repo)
Files that already exist are skipped.
"""
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = os.path.join(HERE, "models")
REPO_STATIC_MODELS = os.path.join(os.path.dirname(HERE), "dps_ravi", "static", "ai", "models")

DOWNLOADS = {
    "yolov12l-face.onnx": "https://github.com/akanametov/yolo-face/releases/download/1.0.0/yolov12l-face.onnx",
    "minifasnet_v1se.onnx": "https://github.com/yakhyo/face-anti-spoofing/releases/download/weights/MiniFASNetV1SE.onnx",
    "yolo11s.pt": "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11s.pt",
}
ANTELOPE_URL = "https://github.com/deepinsight/insightface/releases/download/v0.7/antelopev2.zip"
ANTELOPE_FILES = ("scrfd_10g_bnkps.onnx", "glintr100.onnx")


def fetch(url, dest):
    print(f"  downloading {url}")
    tmp = dest + ".part"
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done / 1e6:7.1f} / {total / 1e6:.1f} MB", end="", flush=True)
    print()
    os.replace(tmp, dest)


def main():
    os.makedirs(MODELS, exist_ok=True)

    if not all(os.path.exists(os.path.join(MODELS, f)) for f in ANTELOPE_FILES):
        print("InsightFace antelopev2 (~360 MB)")
        with tempfile.TemporaryDirectory() as td:
            zpath = os.path.join(td, "antelopev2.zip")
            fetch(ANTELOPE_URL, zpath)
            with zipfile.ZipFile(zpath) as z:
                for name in z.namelist():
                    base = os.path.basename(name)
                    if base in ANTELOPE_FILES:
                        with z.open(name) as src, open(os.path.join(MODELS, base), "wb") as dst:
                            shutil.copyfileobj(src, dst)

    for name, url in DOWNLOADS.items():
        if not os.path.exists(os.path.join(MODELS, name)):
            print(name)
            fetch(url, os.path.join(MODELS, name))

    v2 = os.path.join(MODELS, "minifasnet_v2.onnx")
    if not os.path.exists(v2):
        shutil.copy(os.path.join(REPO_STATIC_MODELS, "minifasnet_v2.onnx"), v2)

    # FP16 copies: ~2x faster on RTX tensor cores, identical results in our tests
    try:
        import onnx
        from onnxconverter_common import float16
    except ImportError:
        print("onnx / onnxconverter-common not installed: skipping FP16 copies (FP32 models will be used)")
    else:
        for name in ("scrfd_10g_bnkps.onnx", "glintr100.onnx"):
            out = os.path.join(MODELS, name.replace(".onnx", "_fp16.onnx"))
            if not os.path.exists(out):
                print("making", os.path.basename(out))
                onnx.save(float16.convert_float_to_float16(onnx.load(os.path.join(MODELS, name)), keep_io_types=True), out)

    print("\nModels ready in", MODELS)
    for f in sorted(os.listdir(MODELS)):
        print(f"  {f:28} {os.path.getsize(os.path.join(MODELS, f)) / 1e6:7.1f} MB")


if __name__ == "__main__":
    sys.exit(main())
