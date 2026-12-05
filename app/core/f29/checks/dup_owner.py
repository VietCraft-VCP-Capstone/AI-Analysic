from bson import ObjectId

from app.api.v1._live import LOC_SP_THAT


def _oid(v):
    try:
        return ObjectId(v)
    except Exception:
        return None


def owners(live_db, matches: list[dict]) -> dict | None:
    try:
        return _owners(live_db, matches)
    except Exception as e:
        print(f"[f29_dup_owner] {type(e).__name__}: {e}", flush=True)
        return None


def _owners(live_db, matches: list[dict]) -> dict:
    pids = list({o for o in (_oid(m.get("product_id")) for m in matches) if o})
    if not pids:
        return None
    found = list(live_db["products"].find({**LOC_SP_THAT, "_id": {"$in": pids}}, {"title": 1, "shop_id": 1}))
    sids = list({p["shop_id"] for p in found if p.get("shop_id")})
    names = {str(s["_id"]): s.get("shop_name") or "" for s in live_db["shops"].find({"_id": {"$in": sids}}, {"shop_name": 1})}
    return {str(p["_id"]): {"title": p.get("title") or "", "shop_name": names.get(str(p.get("shop_id")), "")}
            for p in found}


def label(matches: list[dict], known: dict | None) -> list[dict]:
    if known is None:
        return matches
    return [{**m, **known[m["product_id"]]} for m in matches if m["product_id"] in known]


def shop_names(matches: list[dict]) -> str:
    names = list(dict.fromkeys(m.get("shop_name") for m in matches if m.get("shop_name")))
    return ", ".join(f"“{n}”" for n in names)
