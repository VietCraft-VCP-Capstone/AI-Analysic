import numpy as np
from PIL import Image, ImageOps

SIDE = 4
CROP_MARGIN = 0.1
MINE = ("color", "color_flip", "color_crop")
THEIRS = ("color", "color_crop")


def _grid(img: Image.Image) -> np.ndarray:
    g = np.asarray(img.convert("RGB").resize((SIDE, SIDE), Image.Resampling.BOX), dtype=float) / 255
    return (g / (g.mean() + 0.05) * 0.5).ravel()


def _crop(base: Image.Image) -> Image.Image:
    w, h = base.size
    m = CROP_MARGIN
    return base.crop((int(w * m), int(h * m), int(w * (1 - m)), int(h * (1 - m))))


def color_prints(base: Image.Image) -> dict:
    return {"color": _grid(base), "color_flip": _grid(ImageOps.mirror(base)), "color_crop": _grid(_crop(base))}


def encode(g) -> bytes:
    return np.asarray(g, dtype=np.float16).tobytes()


def _decode(v) -> np.ndarray | None:
    if v is None:
        return None
    if isinstance(v, (bytes, bytearray)):
        return np.frombuffer(v, dtype=np.float16).astype(float)
    return np.asarray(v, dtype=float)


def color_gap(fp: dict, row: dict) -> float | None:
    theirs = [_decode(row.get(k)) for k in THEIRS]
    if any(t is None for t in theirs) or any(fp.get(k) is None for k in MINE):
        return None
    return float(min(np.abs(fp[k] - t).mean() for k in MINE for t in theirs))
