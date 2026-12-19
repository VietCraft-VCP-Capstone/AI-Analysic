"""
Cào giá thị trường thật cho F42 (gợi ý giá) — chạy 2 lần/ngày (6:00 và 18:00 giờ VN).

Nguồn: API tìm kiếm công khai của Tiki (`/api/v2/products`, robots.txt không cấm, không cần
đăng nhập). Không cào Shopee/Lazada vì phải vượt cơ chế chống bot.
Google Trends KHÔNG có giá — dùng ở trend_signal.py để biết nhu cầu đang lên hay xuống.

Dữ liệu "hợp lệ" để làm căn cứ giá:
  - giá trong khoảng PRICE_MIN..PRICE_MAX, tên sản phẩm có nghĩa, đang còn bán;
  - đã có người mua hoặc đánh giá (sold >= 1 hoặc review >= 1): giá đó đã được thị trường
    chấp nhận, không phải giá treo cho có. Tin chưa ai mua vẫn lưu nhưng is_valid=False.

Từ khóa cào: danh sách seed + tiêu đề seller đã nhập ở F42 (f42_query_log), để lấp những
ngành hàng thủ công mà dữ liệu Tiki cũ thiếu (nến, gốm, tranh thêu...).
"""

import argparse
import json
import logging
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import requests

from app.services.f42.vi_text import clean_tokens, normalize_nfc, strip_accents

logger = logging.getLogger(__name__)

TIKI_SEARCH_URL = "https://tiki.vn/api/v2/products"
LISTING_COLLECTION = "market_price_listing"
QUERY_LOG_COLLECTION = "f42_query_log"
RUN_COLLECTION = "collector_run"
SEED_PATH = Path(__file__).resolve().parents[2] / "data" / "seed_keywords.do-not-remove.json"

PRICE_MIN, PRICE_MAX = 1_000, 200_000_000
PER_KEYWORD = 40            # số tin lấy mỗi từ khóa (1 trang)
# Từ khóa chỉ để cào giá; không gộp vào seed_keywords vì file đó còn dùng cho Google Trends và Etsy
PRICE_KEYWORD_PATH = Path(__file__).resolve().parents[2] / "data" / "f42_price_keywords.json"
ROTATE_STEP = 25              # Tiki thường chặn sau vài chục request: mỗi lượt bắt đầu lùi thêm ngần này từ khóa
MAX_FAIL_STREAK = 5           # lỗi liên tiếp ngần này là đang bị chặn, dừng lượt
MAX_REQUESTS = 120          # trần số request mỗi lượt, tránh gây tải cho Tiki
REQUEST_DELAY_S = 2.0       # nghỉ giữa 2 request (+ jitter để tránh WAF)
REQUEST_JITTER_S = 0.8
MAX_CONSECUTIVE_BLOCKS = 5  # dừng sớm nếu bị WAF chặn liên tiếp N lần
TIMEOUT_S = 10
QUERY_LOG_DAYS = 14         # chỉ lấy tiêu đề seller nhập trong 14 ngày gần nhất
QUERY_LOG_TOP = 60
QUERY_HEAD_WORDS = 5        # cắt tiêu đề dài: tìm kiếm Tiki khớp tốt nhất với vài từ đầu
HISTORY_KEEP = 60           # giữ 60 lần giá gần nhất (~1 tháng với 2 lần/ngày)
SOLD_HISTORY_KEEP = 800     # số đã bán qua từng lượt cào (~1 năm): đo tốc độ bán thật theo mùa
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8",
    "Referer": "https://tiki.vn/",
}


class TikiBlockedError(RuntimeError):
    """Tiki WAF trả 403/429 hoặc trang HTML chặn bot."""


def _make_session() -> requests.Session:
    sess = requests.Session()
    sess.headers.update(HEADERS)
    proxy = (os.getenv("TIKI_PROXY") or "").strip()
    if proxy:
        sess.proxies.update({"http": proxy, "https": proxy})
    return sess


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _int(v: Any) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def query_key(text: str) -> str:
    """Khóa so trùng từ khóa: bỏ dấu, thường hoá, tối đa QUERY_HEAD_WORDS từ đầu."""
    return " ".join(strip_accents(t) for t in clean_tokens(text)[:QUERY_HEAD_WORDS])


def parse_tiki_item(raw: Dict[str, Any], keyword: str, fetched_at: datetime) -> Optional[Dict[str, Any]]:
    """Chuẩn hoá 1 tin Tiki. Trả None nếu dữ liệu không dùng được (giá/tên sai, ngừng bán)."""
    if not isinstance(raw, dict):
        return None
    pid = _int(raw.get("id"))
    name = normalize_nfc(str(raw.get("name") or "")).strip()
    price = _int(raw.get("price"))
    if not pid or len(name) < 3 or not (PRICE_MIN <= price <= PRICE_MAX):
        return None
    if str(raw.get("inventory_status") or "available") not in ("available", ""):
        return None

    sold = _int((raw.get("quantity_sold") or {}).get("value") if isinstance(raw.get("quantity_sold"), dict) else 0)
    reviews = _int(raw.get("review_count"))
    list_price = _int(raw.get("original_price")) or _int(raw.get("list_price")) or price
    return {
        "_id": f"tiki_{pid}",
        "source": "tiki",
        "external_id": pid,
        "title": name,
        "price": price,
        "list_price": max(list_price, price),
        "sold": sold,
        "review_count": reviews,
        "rating": float(raw.get("rating_average") or 0),
        "url": f"https://tiki.vn/{raw.get('url_path')}" if raw.get("url_path") else None,
        "keyword": keyword,
        "is_valid": sold >= 1 or reviews >= 1,
        "fetched_at": fetched_at,
    }


def fetch_tiki(keyword: str, session: Optional[requests.Session] = None, limit: int = PER_KEYWORD) -> List[Dict[str, Any]]:
    """Một trang kết quả tìm kiếm Tiki cho `keyword`. Ném `TikiBlockedError` khi WAF trả 403/429 hoặc HTML."""
    http = session or requests
    for attempt in (1, 2):
        res = http.get(TIKI_SEARCH_URL, params={"q": keyword, "limit": limit, "page": 1},
                       headers=HEADERS, timeout=TIMEOUT_S)
        ct = (res.headers.get("content-type") or "").lower()
        is_json = "json" in ct or res.text.lstrip().startswith("{")
        if res.status_code in (403, 429) or (res.status_code == 200 and not is_json):
            if attempt == 1:
                time.sleep(2.5 + random.uniform(0.5, 1.5))
                continue
            raise TikiBlockedError(f"HTTP {res.status_code} (ct={ct[:40]})")
        res.raise_for_status()
        data = res.json().get("data") or []
        now = _now()
        return [it for it in (parse_tiki_item(r, keyword, now) for r in data) if it]
    return []


def seed_keywords() -> List[str]:
    try:
        rows = json.loads(SEED_PATH.read_text(encoding="utf-8"))
        return [r["keyword"] for r in rows if r.get("keyword")]
    except Exception as exc:  # noqa: BLE001
        logger.warning("f42.crawler.seed_load_failed", extra={"error": str(exc)})
        return []


def price_keywords() -> List[str]:
    try:
        return json.loads(PRICE_KEYWORD_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("f42.crawler.price_keywords_load_failed: %s", exc)
        return []


def rotate(keywords: List[str], now: datetime) -> List[str]:
    """Đổi điểm bắt đầu theo từng nửa ngày, để từ khóa cuối danh sách không mãi bị bỏ lại khi Tiki chặn giữa chừng."""
    if not keywords:
        return keywords
    start = int(now.timestamp() // 43200) * ROTATE_STEP % len(keywords)
    return keywords[start:] + keywords[:start]


def seller_queries(db_data: Any, days: int = QUERY_LOG_DAYS, top: int = QUERY_LOG_TOP) -> List[str]:
    """Tiêu đề seller hay nhập gần đây (đã cắt gọn), nhiều lượt trước."""
    if db_data is None:
        return []
    since = _now() - timedelta(days=days)
    try:
        cur = db_data[QUERY_LOG_COLLECTION].find({"last_seen": {"$gte": since}}, {"query": 1}) \
            .sort("count", -1).limit(top)
        return [d["query"] for d in cur if d.get("query")]
    except Exception as exc:  # noqa: BLE001
        logger.warning("f42.crawler.query_log_failed", extra={"error": str(exc)})
        return []


def build_keywords(seeds: Iterable[str], queries: Iterable[str]) -> List[str]:
    """Seed trước, rồi tiêu đề seller; bỏ trùng theo khóa không dấu."""
    out: List[str] = []
    seen = set()
    for text in list(seeds) + list(queries):
        head = " ".join(clean_tokens(text)[:QUERY_HEAD_WORDS])
        key = query_key(head)
        if len(key) < 2 or key in seen:
            continue
        seen.add(key)
        out.append(head)
    return out


def record_seller_query(db_data: Any, title: str) -> None:
    """F42 gọi mỗi lần seller xin gợi ý: chỉ lưu tiêu đề đã cắt gọn, không lưu shop/người dùng."""
    if db_data is None or not title or not title.strip():
        return
    head = " ".join(clean_tokens(title)[:QUERY_HEAD_WORDS])
    key = query_key(head)
    if len(key) < 2:
        return
    try:
        db_data[QUERY_LOG_COLLECTION].update_one(
            {"_id": key},
            {"$set": {"query": head, "last_seen": _now()}, "$inc": {"count": 1}},
            upsert=True,
        )
    except Exception as exc:  # noqa: BLE001 — ghi log thất bại không được làm hỏng gợi ý
        logger.warning("f42.crawler.record_query_failed", extra={"error": str(exc)})


ON_DEMAND_COOLDOWN_H = 12
ON_DEMAND_TIMEOUT_S = 6
ON_DEMAND_RETRY_MIN = 10


TIKI_BLOCK_BACKOFF_S = 30 * 60
_TIKI_BLOCKED_UNTIL = [0.0]


def fetch_on_demand(db_data: Any, title: str, fetch=None) -> bool:
    """
    Seller xin gợi ý cho loại hàng CHƯA có dữ liệu (vd "ốp lưng điện thoại"): cào Tiki ngay 1 request
    thay vì bắt chờ lượt 6h/18h. Mỗi tiêu đề tối đa 1 lần / ON_DEMAND_COOLDOWN_H giờ.
    Trả True nếu vừa lưu được ít nhất 1 tin hợp lệ.
    """
    if db_data is None or not title or not title.strip():
        return False
    if time.time() < _TIKI_BLOCKED_UNTIL[0]:
        return False  # Tiki vừa chặn IP này (403): bỏ qua một lúc, đằng nào cũng không cào được
    head = " ".join(clean_tokens(title)[:QUERY_HEAD_WORDS])
    key = query_key(head)
    if len(key) < 2:
        return False
    try:
        log = db_data[QUERY_LOG_COLLECTION]
        doc = log.find_one({"_id": key}, {"last_crawled": 1}) or {}
        last = doc.get("last_crawled")
        if last is not None:
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if _now() - last < timedelta(hours=ON_DEMAND_COOLDOWN_H):
                return False
        log.update_one({"_id": key}, {"$set": {"query": head, "last_crawled": _now()}}, upsert=True)
        try:
            items = (fetch or fetch_tiki_quick)(head)
        except TikiBlockedError:
            _TIKI_BLOCKED_UNTIL[0] = time.time() + TIKI_BLOCK_BACKOFF_S
            log.update_one({"_id": key}, {"$set": {
                "last_crawled": _now() - timedelta(hours=ON_DEMAND_COOLDOWN_H, minutes=-ON_DEMAND_RETRY_MIN)}})
            raise
        except Exception:
            # Tiki chặn/lỗi thì chưa cào được gì: cho thử lại sau ít phút, không khoá từ khóa suốt 12 giờ
            log.update_one({"_id": key}, {"$set": {
                "last_crawled": _now() - timedelta(hours=ON_DEMAND_COOLDOWN_H, minutes=-ON_DEMAND_RETRY_MIN)}})
            raise
        save_listings(db_data, items)
        return any(it["is_valid"] for it in items)
    except Exception as exc:  # noqa: BLE001 — Tiki chậm/lỗi thì vẫn trả gợi ý "chưa đủ dữ liệu"
        logger.warning("f42.crawler.on_demand_failed", extra={"error": str(exc)})
        return False


def fetch_tiki_quick(keyword: str) -> List[Dict[str, Any]]:
    """Như fetch_tiki nhưng timeout ngắn: đang có seller chờ phản hồi."""
    proxy = (os.getenv("TIKI_PROXY") or "").strip()
    proxies = {"http": proxy, "https": proxy} if proxy else None
    res = requests.get(TIKI_SEARCH_URL, params={"q": keyword, "limit": PER_KEYWORD, "page": 1},
                       headers=HEADERS, timeout=ON_DEMAND_TIMEOUT_S, proxies=proxies)
    ct = (res.headers.get("content-type") or "").lower()
    if res.status_code in (403, 429) or (res.status_code == 200 and "json" not in ct and not res.text.lstrip().startswith("{")):
        raise TikiBlockedError(f"HTTP {res.status_code}")
    res.raise_for_status()
    now = _now()
    return [it for it in (parse_tiki_item(r, keyword, now) for r in (res.json().get("data") or [])) if it]


def save_listings(db_data: Any, items: List[Dict[str, Any]]) -> int:
    """Upsert theo id Tiki; giữ lịch sử giá để thấy giá lên/xuống theo thời gian."""
    from pymongo import UpdateOne

    if not items:
        return 0
    ops = []
    for it in items:
        doc = {k: v for k, v in it.items() if k not in ("_id", "keyword")}
        ops.append(UpdateOne(
            {"_id": it["_id"]},
            {
                "$set": {**doc, "last_seen_at": it["fetched_at"]},
                "$setOnInsert": {"first_seen_at": it["fetched_at"]},
                "$addToSet": {"keywords": it["keyword"]},
                "$push": {
                    "price_history": {"$each": [{"price": it["price"], "at": it["fetched_at"]}], "$slice": -HISTORY_KEEP},
                    "sold_history": {"$each": [{"sold": int(it.get("sold") or 0), "at": it["fetched_at"]}], "$slice": -SOLD_HISTORY_KEEP},
                },
            },
            upsert=True,
        ))
    res = db_data[LISTING_COLLECTION].bulk_write(ops, ordered=False)
    return res.upserted_count + res.modified_count


def ensure_indexes(db_data: Any) -> None:
    db_data[LISTING_COLLECTION].create_index([("last_seen_at", -1)], name="by_last_seen")
    db_data[LISTING_COLLECTION].create_index([("is_valid", 1), ("last_seen_at", -1)], name="valid_recent")
    db_data[QUERY_LOG_COLLECTION].create_index([("last_seen", -1), ("count", -1)], name="recent_popular")


def run_crawl(
    db_data: Any,
    max_requests: int = MAX_REQUESTS,
    delay_s: float = REQUEST_DELAY_S,
    fetch=fetch_tiki,
    sleep=time.sleep,
) -> Dict[str, Any]:
    """Một lượt cào: lấy từ khóa → gọi Tiki từng từ (có nghỉ) → lưu. Trả tóm tắt lượt chạy."""
    started = _now()
    keywords = rotate(build_keywords(seed_keywords() + price_keywords(), seller_queries(db_data)), started)[:max_requests]
    ensure_indexes(db_data)
    session = _make_session()
    n_items = n_valid = n_saved = 0
    errors: List[str] = []
    streak = tried = consecutive_blocks = 0
    for i, kw in enumerate(keywords):
        if i and delay_s > 0:
            sleep(delay_s + random.uniform(0.0, REQUEST_JITTER_S))
        tried += 1
        try:
            items = fetch(kw, session)
            consecutive_blocks = 0
        except TikiBlockedError as exc:
            consecutive_blocks += 1
            errors.append(f"{kw}: TikiBlockedError")
            streak += 1   # bị chặn cũng là một lần lỗi, kẻo chặn xen lỗi mạng thì không bao giờ dừng
            if consecutive_blocks >= MAX_CONSECUTIVE_BLOCKS:
                errors.append(f"stopped_early: Tiki WAF blocked {consecutive_blocks}x ({exc})")
                break
            if streak >= MAX_FAIL_STREAK:
                break
            continue
        except Exception as exc:  # noqa: BLE001 — một từ khóa lỗi không dừng cả lượt
            errors.append(f"{kw}: {type(exc).__name__}")
            streak += 1
            if streak >= MAX_FAIL_STREAK:
                break
            continue
        streak = 0
        n_items += len(items)
        n_valid += sum(1 for it in items if it["is_valid"])
        n_saved += save_listings(db_data, items)

    summary = {
        "job": "f42_market_crawl",
        "started_at": started,
        "finished_at": _now(),
        "keywords": len(keywords),
        "items": n_items,
        "valid_items": n_valid,
        "saved": n_saved,
        "errors": errors[:20],
        "status": "ok" if not errors else ("partial" if len(errors) < tried else "failed"),
    }
    try:
        db_data[RUN_COLLECTION].insert_one(dict(summary))
    except Exception:  # noqa: BLE001
        pass
    return summary


def _main() -> None:
    from pymongo import MongoClient
    from app.config import settings

    ap = argparse.ArgumentParser(description="Cào giá Tiki cho F42 (một lượt).")
    ap.add_argument("--max-requests", type=int, default=MAX_REQUESTS)
    args = ap.parse_args()
    db = MongoClient(settings.MONGO_URI, serverSelectionTimeoutMS=20000)[settings.MONGO_DB_DATA]
    s = run_crawl(db, max_requests=args.max_requests)
    print(f"{s['status']}: {s['keywords']} từ khóa, {s['items']} tin ({s['valid_items']} hợp lệ), "
          f"lưu {s['saved']}, lỗi {len(s['errors'])}")


if __name__ == "__main__":
    _main()
