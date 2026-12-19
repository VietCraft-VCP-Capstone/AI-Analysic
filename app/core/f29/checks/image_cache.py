from datetime import datetime, timezone

import numpy as np

from app.core.f29 import constants

COLL = "f29_image_cache"
INTS = ("phash", "phash_flip", "phash_crop", "dhash")
ARRAYS = ("color", "color_flip", "color_crop")


class Cached:
    __slots__ = ("fp", "display")

    def __init__(self, fp: dict, display: dict):
        self.fp, self.display = fp, display


def _encode_fp(fp: dict) -> dict:
    out = {"sha": fp["sha"]} | {k: str(fp[k]) for k in INTS if k in fp}
    return out | {k: [float(x) for x in fp[k]] for k in ARRAYS if k in fp}


def _decode_fp(raw: dict) -> dict:
    out = {"sha": raw["sha"]} | {k: int(raw[k]) for k in INTS if k in raw}
    return out | {k: np.asarray(raw[k], dtype=np.float64) for k in ARRAYS if k in raw}


def _encode_vec(vec):
    return None if vec is None else np.asarray(vec, dtype=np.float32).astype(np.float16).tobytes()


def _decode_vec(raw):
    return None if raw is None else np.frombuffer(raw, dtype=np.float16).astype(np.float32)


def get_many(urls: list[str], version: str, need_vec: bool) -> dict:
    if not urls:
        return {}
    try:
        docs = constants.store_db()[COLL].find({"url": {"$in": list(urls)}, "v": version})
        out = {}
        for d in docs:
            if need_vec and d.get("vec") is None:
                continue
            out[d["url"]] = (Cached(_decode_fp(d["fp"]), d["display"]), _decode_vec(d.get("vec")))
        return out
    except Exception as e:  # noqa: BLE001
        print(f"[f29_image_cache] get {type(e).__name__}: {e}", flush=True)
        return {}


def put(url: str, version: str, item: Cached, vec) -> None:
    try:
        doc = {"url": url, "v": version, "fp": _encode_fp(item.fp), "display": item.display,
               "vec": _encode_vec(vec), "updated_at": datetime.now(timezone.utc)}
        constants.store_db()[COLL].update_one({"url": url}, {"$set": doc}, upsert=True)
    except Exception as e:  # noqa: BLE001
        print(f"[f29_image_cache] put {type(e).__name__}: {e}", flush=True)
