import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Pattern, Sequence, Tuple

# Cùng loại nhỏ mới là đối thủ: trên 126 sản phẩm thật (24/11/2026) luật từ khoá đưa độ đúng 45% -> 81% (kiểm chéo theo shop), LLM 84%.
LOAI_NHO: Dict[str, Dict[str, Dict[str, str]]] = json.loads(Path(__file__).with_name("competitor_subkind.json").read_text("utf-8"))


def _chuan(s: Optional[str]) -> str:
    return " ".join(unicodedata.normalize("NFC", s or "").lower().split())


def _mau(ws: Sequence[str]) -> Optional[Pattern[str]]:
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(_chuan(w)) for w in ws) + r")(?!\w)") if ws else None


def _nap_luat() -> Dict[str, List[Tuple[str, Optional[Pattern[str]], Optional[Pattern[str]]]]]:
    """{loại hàng: [[loại nhỏ, [từ khoá], [từ chặn]?], ...]}: xét theo thứ tự, mặc định [] phải đứng cuối.
    Từ chặn đứng trước từ khoá thì bỏ qua mục: "Đầm … chân váy tầng" là đầm, không phải chân váy."""
    luat = json.loads(Path(__file__).with_name("competitor_subkind_rules.json").read_text("utf-8"))
    ra = {}
    for t, ds in luat.items():
        ds = [(m[0], m[1], m[2] if len(m) == 3 else []) for m in ds]
        assert all(k in LOAI_NHO.get(t, {}) and all(_chuan(w) for w in ws + chan) for k, ws, chan in ds), f"luật loại nhỏ sai ở {t}"
        assert all(ws for _, ws, _c in ds[:-1]), f"mặc định [] phải đứng cuối ở {t}"
        ra[t] = [(k, _mau(ws), _mau(chan)) for k, ws, chan in ds]
    return ra


LUAT = _nap_luat()


def bat() -> bool:
    return os.environ.get("COMPETITOR_SUBKIND") != "0"


def xep(r: Dict[str, Any], mo_ta: Optional[str]) -> Optional[str]:
    """Tên trước, không khớp mới xét 300 ký tự đầu mô tả; khớp nguyên từ, phân biệt dấu. None = so đối thủ kiểu cũ."""
    ds = LUAT.get(r.get("product_type_name")) or []
    for van in (_chuan(r.get("title")), _chuan((mo_ta or "")[:300])):
        for k, mau, chan in ds:
            khop = mau.search(van) if mau else None
            truoc = chan.search(van) if khop and chan else None
            if khop and not (truoc and truoc.start() < khop.start()):
                return None if k == "test" else k
    k = ds[-1][0] if ds and ds[-1][1] is None else None
    return None if k == "test" else k


def nhan_cua(dong: Sequence[Dict[str, Any]], mo_ta: Dict[str, str]) -> List[Optional[str]]:
    """Loại nhỏ từng dòng; None khi tắt cờ hoặc luật không chắc."""
    return [xep(r, mo_ta.get(r["listing_id"])) for r in dong] if bat() else [None] * len(dong)
