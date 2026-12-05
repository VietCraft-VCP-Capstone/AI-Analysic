import argparse
import io
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import requests
from PIL import Image, ImageOps

from app.core.f29.shared import embedder, image_load, vision
from scripts.f29.train.b1_type.b1_amazon_pick import AMAZON, candidates, ordered
from scripts.f29.train.b1_type.b1_data import DATA

IMG_DIR = AMAZON / "b1_images"
NPZ = DATA / "features/emb_amazon_b1.npz"
PER_TYPE, MIN_TYPE, BATCH, THREADS = 700, 150, 64, 8
MAX_BYTES = 5_000_000
HEADERS = {"User-Agent": "Mozilla/5.0 (research dataset fetch)", "Accept": "image/*"}


def _decode(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img.load()
    return image_load.as_trained(vision.flatten(ImageOps.exif_transpose(img)))


def fetch(row: dict) -> Image.Image | None:
    path = IMG_DIR / f"{row['id']}.jpg"
    try:
        if not path.exists():
            r = requests.get(row["url"], headers=HEADERS, timeout=20)
            if r.status_code != 200 or len(r.content) > MAX_BYTES:
                return None
            _decode(r.content)
            path.write_bytes(r.content)
        return _decode(path.read_bytes())
    except Exception:
        return None


def collect(rows: list[dict], pool) -> tuple[list[dict], list[Image.Image]]:
    kept, imgs = [], []
    for s in range(0, len(rows), BATCH):
        for row, img in zip(rows[s:s + BATCH], pool.map(fetch, rows[s:s + BATCH])):
            if img is not None and len(kept) < PER_TYPE:
                kept.append(row)
                imgs.append(img)
        if len(kept) >= PER_TYPE:
            break
    return kept, imgs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    pools = {t: ordered(rows) for t, rows in sorted(candidates().items())}
    for t, rows in pools.items():
        print(f"{t}: {len(rows)} candidates after shop cap")
    if args.dry_run:
        return
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    rows, vecs = [], []
    with ThreadPoolExecutor(THREADS) as pool:
        for t, cands in pools.items():
            if len(cands) < MIN_TYPE:
                continue
            kept, imgs = collect(cands, pool)
            print(f"{t}: {len(kept)} images", flush=True)
            if len(kept) >= MIN_TYPE:
                rows += kept
                vecs.append(embedder.embed_images(imgs))
    txt = embedder.embed_texts([r["title"] for r in rows])
    np.savez(NPZ, listing_id=np.array([r["id"] for r in rows]), store=np.array([r["store"] for r in rows]),
             y=np.array([r["y"] for r in rows]), title=np.array([r["title"] for r in rows]),
             img=np.concatenate(vecs).astype(np.float32), txt=np.asarray(txt, dtype=np.float32))
    print(f"saved {len(rows)} rows to {NPZ}")


if __name__ == "__main__":
    main()
