import hashlib
import json
from functools import cache
from urllib.parse import urlparse

import numpy as np
from PIL import Image, ImageOps
from scipy.fft import dctn

from app.core.f29.checks.image_cache import Cached
from app.core.f29.checks import make_check
from app.core.f29.checks.dup_color import THEIRS as COLOR_ROW, color_gap, color_prints, encode
from app.core.f29.checks.dup_owner import label, shop_names
from app.core.f29.paths import MODELS
from app.core.f29.score import search_cache
from app.core.f29.shared.vision import dhash, hamming


WHITE = (255, 255, 255)
BLACK = (0, 0, 0)
HASH_SIDE = 32
DCT_KEEP = 8
BLANK_SHARE = 0.98
CROP_MARGIN = 0.1


def _has_alpha(img: Image.Image) -> bool:
    return "A" in img.getbands() or "transparency" in img.info


def _rgba(img: Image.Image) -> Image.Image:
    return ImageOps.exif_transpose(img).convert("RGBA")


def _render(img: Image.Image, bg: tuple) -> Image.Image:
    rgba = _rgba(img)
    return Image.alpha_composite(Image.new("RGBA", rgba.size, (*bg, 255)), rgba).convert("RGB")


def _mostly_white(img: Image.Image, white: Image.Image) -> bool:
    opaque = np.asarray(_rgba(img))[..., 3] > 0
    if not opaque.any():
        return False
    return (np.asarray(white.convert("L"))[opaque] > 245).mean() >= BLANK_SHARE


def _hash_base(img: Image.Image) -> Image.Image:
    white = _render(img, WHITE)
    if _has_alpha(img) and _mostly_white(img, white):
        return _render(img, BLACK)
    return white


def content_sha(img: Image.Image) -> str:
    rgb = _render(img, WHITE)
    return hashlib.sha256(f"{rgb.size}".encode() + rgb.tobytes()).hexdigest()


def _phash_of(rgb: Image.Image) -> int:
    g = np.asarray(rgb.convert("L").resize((HASH_SIDE, HASH_SIDE), Image.Resampling.LANCZOS), dtype=float)
    low = dctn(g, norm="ortho")[:DCT_KEEP, :DCT_KEEP].ravel()
    return int("".join("1" if b else "0" for b in low > np.median(low[1:])), 2)


def _phash_crop(base: Image.Image) -> int:
    w, h = base.size
    m = CROP_MARGIN
    return _phash_of(base.crop((int(w * m), int(h * m), int(w * (1 - m)), int(h * (1 - m)))))


def fingerprint(img: Image.Image) -> dict:
    if isinstance(img, Cached):
        return img.fp
    base = _hash_base(img)
    return {"sha": content_sha(img), "phash": _phash_of(base), "phash_flip": _phash_of(ImageOps.mirror(base)),
            "phash_crop": _phash_crop(base), "dhash": dhash(base), **color_prints(base)}


THRESHOLDS = MODELS / "i_dupes" / "v1" / "thresholds.json"


@cache
def thresholds() -> dict:
    return json.loads(THRESHOLDS.read_text("utf-8"))


INDEX = "f29_image_index"
CLOUDINARY = "res.cloudinary.com"
HASH_KEYS = ("phash", "phash_flip", "phash_crop")
ROW_HASH = ("phash", "phash_crop")
ACTIONS = {
    "external": "Ảnh lấy từ {host}. Hãy tải ảnh do shop tự chụp hoặc tự thiết kế.",
    "same": "Ảnh này đang dùng cho sản phẩm khác của chính shop.",
    "same_similar": "Ảnh này gần giống ảnh khác của chính shop. Kiểm tra lại nếu là cùng một sản phẩm.",
    "other": "Ảnh này cũng xuất hiện ở shop khác. Chỉ để tham khảo.",
    "other_named": "Ảnh này cũng xuất hiện ở shop {names}. Chỉ để tham khảo.",
}


def external_host(url: str) -> str | None:
    host = urlparse(url).hostname
    return None if host in (None, CLOUDINARY) else host


def _pid(product: dict) -> str:
    return str(product["_id"])


def _hex(h: int) -> str:
    return format(h, "016x")


def _vec(vec) -> bytes | None:
    return None if vec is None else np.asarray(vec, dtype=np.float16).tobytes()


def _decode(v) -> np.ndarray:
    if isinstance(v, (bytes, bytearray)):
        return np.frombuffer(v, dtype=np.float16).astype(float)
    return np.asarray(v, dtype=float)


def as_row(fp: dict, vec) -> dict:
    row = {"content_sha": fp["sha"], "vec": _vec(vec)} | {k: encode(fp[k]) for k in COLOR_ROW}
    return row | {k: _hex(fp[k]) for k in (*HASH_KEYS, "dhash")}


def index_images(db, product: dict, items: list[tuple], keep_urls: list[str] | None = None) -> None:
    pid = _pid(product)
    keep = keep_urls if keep_urls is not None else [item[0] for item in items]
    db[INDEX].delete_many({"product_id": pid, "url": {"$nin": keep}})
    docs = []
    for url, kind, fp, vec in items:
        if fp is None:
            continue
        doc = {**as_row(fp, vec), "product_id": pid, "url": url,
               "shop_id": str(product["shop_id"]), "kind": kind}
        db[INDEX].update_one({"product_id": pid, "url": url}, {"$set": doc}, upsert=True)
        docs.append(doc)
    _remember(db, pid, keep, docs)


def _remember(db, pid: str, keep: list[str], docs: list[dict]) -> None:
    fresh = {d["url"] for d in docs}
    gone = lambda r: r.get("product_id") == pid and (r.get("url") not in keep or r.get("url") in fresh)
    search_cache.update(search_cache.db_scope(db, INDEX), lambda rows: [r for r in rows if not gone(r)] + docs)


def _cos(a, b) -> float | None:
    if a is None or b is None:
        return None
    a, b = _decode(a), _decode(b)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))


def pix_hd(fp: dict, row: dict) -> int:
    return min(hamming(fp[k], int(row[r], 16)) for k in HASH_KEYS for r in ROW_HASH)


def same_pixels(fp: dict, row: dict, th: dict) -> bool:
    hd = pix_hd(fp, row)
    if hd > th["h"]:
        return False
    aligned = hamming(fp["phash"], int(row["phash"], 16)) <= th["h"]
    if aligned and row.get("dhash") and hamming(fp["dhash"], int(row["dhash"], 16)) > th["d"]:
        return False
    gap = color_gap(fp, row)
    return hd <= th["h_alone"] if gap is None else gap <= th["color"]


def match_level(fp: dict, vec, row: dict, th: dict) -> str | None:
    if fp["sha"] == row["content_sha"]:
        return "exact"
    if same_pixels(fp, row, th):
        return "near"
    cos = _cos(vec, row.get("vec"))
    if cos is not None and cos >= th["c"]:
        return "similar"
    return None


def find_matches(rows: list[dict], product: dict, fp: dict, vec, th: dict) -> list[dict]:
    shop = str(product["shop_id"])
    out = []
    for row in rows:
        level = match_level(fp, vec, row, th)
        if level:
            cos = _cos(vec, row.get("vec"))
            out.append({"product_id": row["product_id"], "url": row.get("url"), "shop_id": row["shop_id"],
                        "same_shop": row["shop_id"] == shop,
                        "level": level, "cos": None if cos is None else round(cos, 4)})
    return out


SHARED_MIN_IMAGES = 3


def shared_slot(i: int, n: int) -> bool:
    return n >= SHARED_MIN_IMAGES and i == n - 1


def _match_checks(i: int, matches: list[dict], shared: bool = False) -> list[dict]:
    same = [] if shared else [m for m in matches if m["same_shop"]]
    other = [m for m in matches if not m["same_shop"] and m["level"] != "similar"]
    out = []
    if same:
        strong = any(m["level"] != "similar" for m in same)
        out.append(make_check(f"duplicate_same_shop:{i}", "duplicate", "warn" if strong else "info",
                              {"matches": same}, ACTIONS["same" if strong else "same_similar"]))
    if other:
        names = shop_names(other)
        action = ACTIONS["other_named"].format(names=names) if names else ACTIONS["other"]
        out.append(make_check(f"duplicate_other_shop:{i}", "duplicate", "info", {"matches": other}, action))
    return out


ROW_FIELDS = dict.fromkeys(("product_id", "shop_id", "url", "content_sha", "vec", "dhash", *ROW_HASH, *COLOR_ROW), 1)

def _index_rows(db) -> list[dict]:
    return search_cache.per_db(db, INDEX, lambda: list(db[INDEX].find({}, ROW_FIELDS)))


def check_product(db, product: dict, images: list[tuple], vecs: list, th: dict, owners_of=None) -> list[dict]:
    checks, found = [], []
    rows = [r for r in _index_rows(db) if r.get("product_id") != _pid(product)] \
        if any(img is not None for _, img in images) else []
    for i, (url, img) in enumerate(images):
        vec = vecs[i] if i < len(vecs) else None
        host = external_host(url)
        if host:
            checks.append(make_check(f"duplicate_external:{i}", "duplicate", "warn", {"host": host},
                                     ACTIONS["external"].format(host=host)))
        if img is not None:
            found.append((i, find_matches(rows, product, fingerprint(img), vec, th)))
    all_matches = [m for _, ms in found for m in ms]
    known = owners_of(all_matches) if owners_of and all_matches else None
    for i, ms in found:
        checks += _match_checks(i, label(ms, known), shared_slot(i, len(images)))
    return checks
