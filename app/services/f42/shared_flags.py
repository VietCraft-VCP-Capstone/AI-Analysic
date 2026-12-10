"""Cờ đúng/sai lưu trong Redis (dùng chung giữa các tiến trình, giữ qua lần khởi động lại).

Dùng cho kết quả đắt mà không đổi theo thời gian ngắn: AI phán tin khác loại, link Tiki đã gỡ.
Redis lỗi hoặc không có: trả rỗng / bỏ qua, nơi gọi tự tính lại như trước.
"""
import hashlib
import logging
from typing import Dict, Iterable, Mapping

from app.core.redis_cache import _get_client

logger = logging.getLogger(__name__)


def _rkey(prefix: str, key: str) -> str:
    return f"f42:{prefix}:" + hashlib.sha1(key.encode("utf-8")).hexdigest()


def load(prefix: str, keys: Iterable[str]) -> Dict[str, bool]:
    keys = list(dict.fromkeys(keys))
    cli = _get_client()
    if cli is None or not keys:
        return {}
    try:
        vals = cli.mget([_rkey(prefix, k) for k in keys])
    except Exception as exc:  # noqa: BLE001 — Redis lỗi thì tính lại như chưa có cache
        logger.debug("f42.shared_flags.load_failed: %s", exc)
        return {}
    return {k: v == "1" for k, v in zip(keys, vals) if v in ("0", "1")}


def save(prefix: str, flags: Mapping[str, bool], ttl_s: int) -> None:
    cli = _get_client()
    if cli is None or not flags:
        return
    try:
        pipe = cli.pipeline(transaction=False)
        for k, v in flags.items():
            pipe.setex(_rkey(prefix, k), ttl_s, "1" if v else "0")
        pipe.execute()
    except Exception as exc:  # noqa: BLE001
        logger.debug("f42.shared_flags.save_failed: %s", exc)
