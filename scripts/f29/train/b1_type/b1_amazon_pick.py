import gzip
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[5]
AMAZON = ROOT / "agent-skills/ai-data-train-prod/amazon23"
META = AMAZON / "meta_Handmade_Products.jsonl.gz"
PER_STORE = 20
END = r"(?: >|$)"
RULES = {
    "tui": r"^Clothing, Shoes & Accessories > Handbags & Shoulder Bags",
    "that_lung": r"^Clothing, Shoes & Accessories > (?:Men|Women) > Accessories > Belts",
    "trang_suc": r"^Jewelry > (?:Necklaces|Earrings|Bracelets|Rings)",
    "tranh_anh": r"^Home & Kitchen > Artwork > (?:Prints|Paintings)",
    "trang_tri": r"^Home & Kitchen > Home Décor > (?:Decorative Accessories > (?:Figurines|Sculptures)|Vases)",
    "ly_tach": r"^Home & Kitchen > Kitchen & Dining > Tableware > Cups, Mugs & Saucers",
    "phu_kien_dien_thoai": r"^Electronics Accessories > Cell Phone Accessories",
}
PATTERNS = {t: re.compile(p + END) for t, p in RULES.items()}


def label(categories: list | None) -> str | None:
    path = " > ".join((categories or [])[1:])
    return next((t for t, p in PATTERNS.items() if p.search(path)), None)


def main_url(images: list) -> str | None:
    main = [i for i in images if i.get("variant") == "MAIN"] or images
    return main[0].get("large") if main else None


def candidates() -> dict[str, list[dict]]:
    out = defaultdict(list)
    with gzip.open(META, "rt") as fh:
        for line in fh:
            d = json.loads(line)
            t, url = label(d.get("categories")), main_url(d.get("images") or [])
            if t and url and d.get("title"):
                out[t].append({"id": d["parent_asin"], "store": d.get("store") or d["parent_asin"],
                               "title": d["title"], "url": url, "y": t})
    return out


def ordered(rows: list[dict], seed: int = 0) -> list[dict]:
    seen, out = Counter(), []
    for i in np.random.default_rng(seed).permutation(len(rows)):
        r = rows[i]
        if seen[r["store"]] < PER_STORE:
            seen[r["store"]] += 1
            out.append(r)
    return out
