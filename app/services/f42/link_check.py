"""Tin Tiki đã gỡ thì không làm minh chứng được: người bán bấm vào chỉ thấy trang lỗi."""

import json
import logging
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Optional, Sequence, Set, Tuple

from app.services.f42 import shared_flags

logger = logging.getLogger(__name__)

TIMEOUT_S = 3
TTL_S = 86400
WORKERS = 5  # gửi 20 cùng lúc thì Tiki trả 429 cho gần nửa số link
_TIKI_RE = re.compile(r"^https://tiki\.vn/[^?#]*-p(\d+)\.html")
# shortcut: cache trong RAM mỗi tiến trình; nhiều tiến trình hoặc cần giữ qua khởi động lại thì lưu vào Mongo
_CACHE: Dict[str, Tuple[bool, float]] = {}  # mã sản phẩm -> (đã gỡ, lúc kiểm tra)


def _is_gone(pid: str) -> Optional[bool]:
    """True: Tiki trả 404. False: còn. None: không kiểm tra được (mạng lỗi, bị chặn)."""
    req = urllib.request.Request(f"https://tiki.vn/api/v2/products/{pid}", headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            json.load(resp)   # trang chặn bot vẫn trả 200 nhưng không phải JSON: coi là chưa kiểm tra được
            return False
    except urllib.error.HTTPError as exc:
        return True if exc.code == 404 else None
    except Exception as exc:  # noqa: BLE001 — lỗi mạng không được làm hỏng gợi ý giá
        logger.debug("f42.link_check_failed: %s", exc)
        return None


def dead_urls(urls: Sequence[Optional[str]]) -> Set[str]:
    """Các link Tiki chắc chắn đã gỡ. Không chắc thì giữ lại; link nguồn khác không kiểm tra."""
    pids = {u: m.group(1) for u in urls if u and (m := _TIKI_RE.match(u))}
    now = time.time()
    todo = [p for p in set(pids.values()) if p not in _CACHE or now - _CACHE[p][1] > TTL_S]
    if todo:  # tiến trình khác / trước lần khởi động lại đã kiểm tra trong TTL_S thì dùng luôn
        got = shared_flags.load("link", todo)
        _CACHE.update({p: (g, now) for p, g in got.items()})
        todo = [p for p in todo if p not in got]
    if todo:
        checked: Dict[str, bool] = {}
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            for pid, gone in zip(todo, pool.map(_is_gone, todo)):
                if gone is not None:
                    _CACHE[pid] = (gone, now)
                    checked[pid] = gone
        shared_flags.save("link", checked, TTL_S)
    return {u for u, p in pids.items() if _CACHE.get(p, (False, 0))[0]}
