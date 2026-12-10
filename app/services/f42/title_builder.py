"""
F42: tên gợi ý dựa trên từ khóa đang hot (Google gợi ý/Trends, từ khóa bán chạy trên sàn, cụm hay dùng ở tin giống).

AI hay chèn câu đệm ("cho phong cách trẻ trung") khi người bán nhập ít. Ở đây:
  - title_keywords: giữ từ khóa hot ĐÚNG sản phẩm: trùng ít nhất 2 chữ với tên người bán, chỉ thêm tối đa 3 chữ mới,
    không phải câu hỏi/khen và không thêm thuộc tính người bán chưa ghi (màu, chất liệu, giới tính, kiểu cổ/tay...);
  - drop_filler: bỏ tên AI viết chứa câu đệm khen chung chung mà người bán không ghi;
  - fill_titles: bù cho đủ số tên bằng tên người bán + phần chữ MỚI của từ khóa hot, qua cùng bộ kiểm tra nội dung.
Không đủ từ khóa phù hợp thì trả ít tên hơn, không độn.
"""

import re
from typing import Iterable, List, Set

from app.services.f42 import config
from app.services.f42.comparable_pricing import _RISKY_TAG, _contains, _prep
from app.services.f42.content_validator import TITLE_MAX_LEN, find_violations
from app.services.f42.input_parser import without_colors
from app.services.f42.tag_curator import _ATTRIBUTES, normalize_tag
from app.services.f42.vi_text import contains_phrase_boundary, contains_phrase_lenient

TITLE_COUNT = 5
# Câu hỏi, lời khen chung chung: không mô tả sản phẩm
_BAD_EXTRA = {_prep(w) for w in ("gì", "nào", "không", "đâu", "sao", "đẹp", "xinh", "rẻ", "hot")}
_FILLER = ("trẻ trung", "thoải mái", "mọi dịp", "mát mẻ", "thời trang", "thanh lịch", "sang trọng",
           "năng động", "áo gì", "cho nam", "cho nữ", "hoàn hảo", "đẹp", "lý tưởng")


def title_keywords(candidates: Iterable[str], seller_title: str, seller_text: str, banned: Set[str] = frozenset(),
                   limit: int = 12) -> List[str]:
    seller_words = set(_prep(seller_title).split())
    seller_prep = _prep(seller_text)
    banned_prep = {_prep(b) for b in banned if b}
    out: List[str] = []
    seen: Set[str] = set()
    for raw in candidates:
        kw = normalize_tag(raw)
        pairs = [(w, _prep(w)) for w in kw.split() if _prep(w)]
        extra = [(w, p) for w, p in pairs if p not in seller_words]
        key = " ".join(p for _, p in pairs)
        if not (2 <= len(pairs) <= 6) or len(pairs) - len(extra) < 2 or not 1 <= len(extra) <= 3 or key in seen:
            continue
        if any(p in _BAD_EXTRA or any(ch.isdigit() for ch in p) for _, p in extra):
            continue
        extra_prep = " ".join(p for _, p in extra)
        if any(_contains(extra_prep, a) and not _contains(seller_prep, a) for a in _ATTRIBUTES):
            continue
        if any(_contains(key, r) for r in _RISKY_TAG) or any(_contains(key, b) for b in banned_prep):
            continue
        seen.add(key)
        out.append(kw)
        if len(out) >= limit:
            break
    return out


def drop_filler(titles: Iterable[str], seller_text: str) -> List[str]:
    return [t for t in titles
            if not any(contains_phrase_boundary(t, f) and not contains_phrase_lenient(seller_text, f) for f in _FILLER)]


def fill_titles(titles: List[str], base_title: str, keywords: Iterable[str], seller_text: str,
                banned: Set[str] = frozenset(), limit: int = TITLE_COUNT) -> List[str]:
    out = strip_colors(titles)
    base = (base_title or "").strip()
    if not base or len(out) >= limit:
        return out[:limit]
    base = without_colors(base) or base  # tên sàn/hãng lớn không ghi màu (màu nằm ở phân loại hàng và mô tả)
    base_words = set(_prep(base).split())
    seen = {_prep(t) for t in out}

    def add(title: str) -> None:
        title = f"{title[:1].upper()}{title[1:]}".strip()
        if len(out) < limit and len(title) <= TITLE_MAX_LEN and _prep(title) not in seen                 and not find_violations(title, seller_text, banned, config):
            seen.add(_prep(title))
            out.append(title)

    kws = list(keywords)
    add(base)
    for kw in kws:  # tên người bán + chữ mới của từ khóa hot
        extra = [w for w in str(kw).split() if _prep(w) not in base_words]
        if extra:
            add(f"{base} {' '.join(extra)}")
    extras = [[w for w in str(kw).split() if _prep(w) not in base_words] for kw in kws]
    for i, a in enumerate(extras):  # tên dài hơn: ghép chữ mới của 2 từ khóa hot khác nhau
        for b in extras[i + 1:]:
            if a and b and not set(map(_prep, a)) & set(map(_prep, b)):
                add(f"{base} {' '.join(a + b)}")
    for kw in kws:  # từ khóa hot đứng riêng
        add(kw)
    # Vẫn thiếu: ghép lại các đoạn ngăn bởi dấu phẩy của chính các tên AI đã viết (head + một đoạn khác)
    segs = [[p.strip() for p in t.split(",") if p.strip()] for t in list(out)]
    for parts in segs:
        for other in segs:
            for seg in other[1:]:
                if parts[0] and _prep(seg) not in _prep(parts[0]):
                    add(f"{parts[0]}, {seg}")
    return out


def strip_colors(titles: Iterable[str]) -> List[str]:
    out: List[str] = []
    for t in titles:
        t = re.sub(r"\s+,", ",", re.sub(r"(,\s*){2,}", ", ", without_colors(t) or t)).strip(" ,")  # bỏ dấu phẩy thừa sau khi cắt màu
        if _prep(t) not in {_prep(x) for x in out}:
            out.append(t)
    return out
