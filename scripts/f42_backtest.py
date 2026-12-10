"""
Backtest độ chính xác gợi ý giá F42 (leave-one-out trên kho Tiki).

Mỗi sản phẩm mẫu: lấy tiêu đề làm câu hỏi, loại chính nó khỏi kho, xem giá gợi ý lệch bao nhiêu so với giá thật.
So với baseline "trung vị giá cùng ngành hàng".
Chạy:  cd AI-Analysic && .venv/Scripts/python.exe -X utf8 scripts/f42_backtest.py [--n 1500] [--seed 7]
Kết quả: scripts/f42_backtest_result.json
Giới hạn: kho có thể chứa tin gần trùng của cùng một sản phẩm (khác người bán), nên số đo hơi lạc quan.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, ".")
from app.services.f42.comparable_pricing import ComparableIndex  # noqa: E402

OUT = Path(__file__).with_name("f42_backtest_result.json")


def _stats(rows, key):
    ape = np.array([r[key] for r in rows], dtype=float)
    return {"n": len(rows), "mape": round(float(ape.mean()) * 100, 1), "median_ape": round(float(np.median(ape)) * 100, 1),
            "within_20pct": round(float((ape <= 0.2).mean()) * 100, 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=1500)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()

    idx = ComparableIndex.get()
    if idx is None:
        sys.exit("Không nạp được kho Tiki (parquet).")

    rng = np.random.default_rng(a.seed)
    sample = rng.choice(idx.n_docs, size=min(a.n, idx.n_docs), replace=False)
    groups = np.array(idx.groups)

    rows, skipped = [], 0
    for i in sample:
        true = float(idx.prices[i])
        est = idx.estimate(idx.titles[i], exclude_idx=int(i))
        if not est.usable or est.p50 <= 0:
            skipped += 1
            continue
        same = (groups == groups[i]) & (np.arange(idx.n_docs) != i)
        base = float(np.median(idx.prices[same])) if same.sum() >= 5 else None
        rows.append({
            "conf": est.confidence, "true": true, "p50": est.p50,
            "ape": abs(est.p50 - true) / true,
            "base_ape": abs(base - true) / true if base else None,
            "in_iqr": est.p25 <= true <= est.p75,
            "below_p90": true <= est.p90,
        })

    paired = [r for r in rows if r["base_ape"] is not None]
    res = {
        "sampled": int(len(sample)), "answered": len(rows), "coverage_pct": round(100 * len(rows) / len(sample), 1),
        "overall": _stats(rows, "ape"),
        "baseline_same_rows": _stats(paired, "base_ape"),
        "model_same_rows": _stats(paired, "ape"),
        "in_p25_p75_pct": round(100 * float(np.mean([r["in_iqr"] for r in rows])), 1),
        "below_p90_pct": round(100 * float(np.mean([r["below_p90"] for r in rows])), 1),
        "by_confidence": {c: _stats([r for r in rows if r["conf"] == c], "ape")
                          for c in ("high", "medium", "low") if any(r["conf"] == c for r in rows)},
    }
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
