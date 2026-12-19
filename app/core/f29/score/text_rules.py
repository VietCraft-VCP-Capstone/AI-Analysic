import json
import re
import unicodedata
from collections import Counter
from functools import cache
from pathlib import Path
from typing import List

from app.core.f29.paths import CONFIG, DATA
from app.core.f29.constants import MAX_TITLE_LENGTH, MIN_TITLE_LENGTH
from app.core.f29.shared.lexicon import compatible, material_classes, materials as li_materials, phrases
from app.core.f29.shared.normalize import canon, fold, norm as li_norm, same


MATERIALS: dict[str, list[str]] = json.loads(
    (DATA / "materials.json").read_text("utf-8"))
LABEL = re.compile(r"(?:chất liệu|chat lieu|thành phần|thanh phan|material)[ \t]*:[ \t]*(?:\n[ \t]*)?([^\n!?;]*?)(?:[!?;\n]|\.(?!\d)|$)",
                   re.IGNORECASE)
LABEL_WORDS = ("chat lieu", "thanh phan", "material")


def norm(text: str) -> str:
    return " ".join(canon(text).split())


def strip_accents(text: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFD", text or "") if not unicodedata.combining(c))
    return plain.replace("đ", "d").replace("Đ", "D")


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<!\d)\.|\.(?!\d)|[!?;\n]", unicodedata.normalize("NFC", text or ""))
    cleaned = (re.sub(r"^\s*[-•*]+", "", p).strip() for p in parts)
    return [p for p in cleaned if p]


def material_line(text: str) -> tuple[str | None, str]:
    text = unicodedata.normalize("NFC", text or "").replace("\r\n", "\n")
    m = LABEL.search(text)
    if not m:
        return None, text
    rest = " ".join(p for p in (text[:m.start()].strip(), text[m.end():].strip()) if p)
    return norm(m.group(1)) or None, rest


def find_materials(text: str) -> list[str]:
    return material_classes(text)


SCRAPED = re.compile(
    r"icon[\s_-]*(?:arrow|chevron|caret|close|heart|star|share|cart|search)"
    r"(?:[\s_-]*(?:left|right|up|down))?(?:[\s_-]*(?:bold|outline|filled|fill|thin|regular|solid))?"
    r"|\b(?:share|chia sẻ)\s*:"
    r"|\b(?:favorite|yêu thích|lượt thích)\s*\(\s*[\d.,]+\s*k?\s*\)"
    r"|\bđã bán\s*[\d.,]+\s*k?\b"
    r"|\b(?:mua ngay|thêm vào giỏ hàng|thêm vào giỏ|add to cart|buy now|xem thêm)\b"
    r"|https?://\S+|www\.\S+",
    re.IGNORECASE,
)
CONTACT = re.compile(
    r"(?:\b(?:liên hệ|lh|sđt|sdt|hotline)\s*:?\s*)?(?:(?<!\d)0(?:[\s.-]?\d){9}(?!\d)|\bzalo\b|\b(?:fb|facebook)\.com\S*)",
    re.IGNORECASE,
)
EDGE = " -–|:,·.;/"


def _clean(title: str) -> str:
    text = CONTACT.sub(" ", SCRAPED.sub(" ", title))
    return re.sub(r"\s+", " ", text).strip(EDGE)


def _short(parts: List[str]) -> str:
    return ", ".join(f"“{p.strip()[:30]}”" for p in dict.fromkeys(parts))


def _stuffed(title: str) -> str | None:
    words = re.findall(r"\w+", title.lower())
    pairs = Counter(" ".join(words[i:i + 2]) for i in range(len(words) - 1))
    top = pairs.most_common(1)
    return top[0][0] if top and top[0][1] >= 3 else None


def _shouting(title: str) -> bool:
    letters = [c for c in title if c.isalpha()]
    return len(letters) >= 15 and sum(c.isupper() for c in letters) / len(letters) >= 0.8


def check(title: str) -> List[dict]:
    hints: List[dict] = []
    scraped = [m.group(0) for m in SCRAPED.finditer(title)]
    contact = [m.group(0) for m in CONTACT.finditer(title)]
    cleaned = _clean(title)
    suggestion = cleaned if cleaned != title.strip() and len(cleaned) >= MIN_TITLE_LENGTH else None
    if scraped:
        hints.append({"type": "warning", "field": "title", "target": suggestion,
                      "message": f"Tên sản phẩm có chữ thừa copy từ trang khác: {_short(scraped)}"})
    if contact:
        hints.append({"type": "warning", "field": "title", "target": suggestion,
                      "message": f"Tên sản phẩm chứa thông tin liên hệ ({_short(contact)}), sàn không cho phép"})
    if not scraped and (len(title) < MIN_TITLE_LENGTH or len(title) > MAX_TITLE_LENGTH):
        hints.append({"type": "info", "field": "title", "message":
                      f"Tên sản phẩm dài {len(title)} ký tự, nên trong khoảng {MIN_TITLE_LENGTH}-{MAX_TITLE_LENGTH} ký tự"})
    stuffed = _stuffed(title)
    if stuffed:
        hints.append({"type": "info", "field": "title",
                      "message": f"Tên lặp lại cụm “{stuffed}” nhiều lần, nên viết gọn để khách dễ đọc"})
    if _shouting(title):
        hints.append({"type": "info", "field": "title",
                      "message": "Tên viết hoa toàn bộ, nên chỉ viết hoa chữ cái đầu cho dễ đọc"})
    return hints


PARAMS_PATH = CONFIG / "price_params.json"
DEFAULT_PARAMS = {"materials": {}, "min_peers": 8, "full_n": 8}


def _declared(product: dict) -> frozenset:
    raw = product.get("materials")
    raw = [raw] if isinstance(raw, str) else raw if isinstance(raw, list) else []
    declared = [m for m in raw if isinstance(m, str) and m.strip()]
    if not declared:
        return frozenset()
    tokens = li_norm(" , ".join(declared)).split()
    found = [t for t in li_materials(" , ".join(declared))
             if any(all(same(x, w) for x, w in zip(tokens[i:], t.split())) for i in range(len(tokens) - len(t.split()) + 1))]
    return frozenset(found or [li_norm(m) for m in declared])


def _titled(product: dict) -> frozenset:
    title = product.get("title")
    return frozenset(li_materials(title)) if isinstance(title, str) else frozenset()


def material_conflict(product: dict) -> tuple[list[str], list[str]] | None:
    declared, titled = _declared(product), _titled(product)
    return None if compatible(declared, titled) else (sorted(declared), sorted(titled))


def materials_of(product: dict) -> frozenset:
    declared, titled = _declared(product), _titled(product)
    return frozenset() if not compatible(declared, titled) else declared or titled


@cache
def price_params(path: Path = PARAMS_PATH) -> dict:
    try:
        loaded = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        loaded = {}
    return DEFAULT_PARAMS | loaded


def material_price_factor(materials) -> float:
    if not materials:
        return 1.0
    mats = [materials] if isinstance(materials, str) else list(materials)
    known = price_params()["materials"]
    found = [v for m in mats for k, v in known.items() if f" {k} " in f" {fold(str(m)).strip()} "]
    return round(float(max(found)), 3) if found else 1.0


def mentions(text: str, terms) -> list[str]:
    return phrases(text, terms)


def has_material(product: dict) -> bool:
    raw = " . ".join(v for v in (product.get("title"), product.get("description")) if isinstance(v, str))
    return bool(li_materials(raw, garment=True))
