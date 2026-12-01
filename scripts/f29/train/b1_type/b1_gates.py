import json
from collections import defaultdict

import joblib
import numpy as np

from app.core.f29.checks import category as cat
from app.core.f29.checks.duplicates import INDEX, _decode
from app.core.f29.checks.run import _mean
from app.core.f29.shared import embedder
from scripts.f29.train.b1_type.b1_amazon_pick import RULES
from scripts.f29.train.b1_type.b1_data import ROOT, load, split_all
from scripts.f29.train.b1_type.b1_stats import NAMES

OLD = ROOT / "agent-skills/ai-data-achirved/b1_type_v1_truoc_amazon_2026-12-01"
SOURCES = ("img", "txt", "tfidf", "zeroshot")
F1_MIN, DROP_MAX = 0.80, 0.02


def _art(folder) -> dict:
    art = joblib.load(folder / "model.joblib")
    art["prompts"] = np.load(folder / "prompts.npy") if art["zs_mix"] > 0 else None
    return art


def g2() -> dict:
    d = load()
    te = split_all(d, 0)[2]
    te = te[te < d["n_tf"]]
    top1 = lambda art: float((NAMES[cat.probs(art, d["img"][te], d["txt"][te]).argmax(1)] == d["y"][te]).mean())
    old, new = top1(_art(OLD)), top1(_art(cat.B1_DIR))
    return {"old_top1": round(old, 4), "new_top1": round(new, 4), "pass": new >= old - DROP_MAX}


def _urls(images) -> set[str]:
    urls = (i if isinstance(i, str) else (i or {}).get("url") for i in images or [])
    return {u for u in urls if u}


def g4(types: set[str]) -> dict:
    from app.api.v1._live import LOC_SP_THAT, db_live
    from app.core.f29 import constants
    cat.TRAINED = frozenset(cat.TRAINED | types)
    index, out = constants.store_db()[INDEX], defaultdict(list)
    for p in db_live()["products"].find(LOC_SP_THAT, {"title": 1, "categories": 1, "images": 1}):
        t = cat.vc_type(cat.category_name(p))
        if t not in types:
            continue
        urls = _urls(p.get("images"))
        vecs = [_decode(r["vec"]) for r in index.find({"product_id": str(p["_id"])}, {"vec": 1, "url": 1})
                if r.get("vec") is not None and r.get("url") in urls]
        checks = cat.category_checks(p, _mean(vecs), embedder.embed_texts([p["title"]])[0])
        sev = checks[0]["severity"] if checks else "none"
        out[t].append({"severity": sev, "title": p["title"][:70], "top3": (checks[0]["evidence"] if checks else {}).get("top3")})
    return out


def main() -> None:
    path = cat.B1_DIR / "metrics.json"
    m = json.loads(path.read_text("utf-8"))
    new = set(RULES) & set(m["trained_types"])
    g1 = {k: m["compare"][k]["delta_ci95"] for k in SOURCES}
    g3 = {t: m["per_class_f1"].get(t, 0.0) for t in sorted(new)}
    vc = g4(new)
    gates = {"G1": {"ci": g1, "pass": all(lo > 0 for lo, _ in g1.values())}, "G2": g2(),
             "G3": {t: {"f1": f, "pass": f >= F1_MIN} for t, f in g3.items()},
             "G4": {t: {"items": vc.get(t, []), "pass": all(i["severity"] != "warn" for i in vc.get(t, []))}
                    for t in sorted(new)}}
    ok = gates["G1"]["pass"] and gates["G2"]["pass"]
    gates["enabled"] = sorted(t for t in new if ok and gates["G3"][t]["pass"] and gates["G4"][t]["pass"]) if ok else []
    m["gates"] = gates
    path.write_text(json.dumps(m, ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps(gates, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
