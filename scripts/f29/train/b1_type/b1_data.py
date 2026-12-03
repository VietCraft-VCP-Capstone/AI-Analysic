from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from app.core.f29.checks import category as cat
from scripts.f29.eval_kit import group_split, near_dup_clusters

ROOT = Path(__file__).resolve().parents[5]
DATA = ROOT / "agent-skills/ai-data-train-prod/data-li"
NPZ = DATA / "features/emb_tikifashion.npz"
PARQUET = DATA / "clean/tikifashion.parquet"
AMAZON_NPZ = DATA / "features/emb_amazon_b1.npz"


def _tikifashion() -> dict:
    d = np.load(NPZ)
    labels = [cat.TREE["tikifashion"][c] for c in d["category"]]
    keep = np.array([t is not None for t in labels])
    ids = d["listing_id"][keep]
    caption = pd.read_parquet(PARQUET).set_index("listing_id")["caption"]
    return {"img": d["img"][keep], "txt": d["txt"][keep], "y": np.array([t for t in labels if t is not None]),
            "name": caption.loc[ids].to_numpy(), "store": np.full(int(keep.sum()), "", dtype=object)}


def _amazon() -> dict | None:
    if not AMAZON_NPZ.exists():
        return None
    d = np.load(AMAZON_NPZ)
    return {"img": d["img"], "txt": d["txt"], "y": d["y"], "name": d["title"].astype(object),
            "store": d["store"].astype(object)}


def load() -> dict:
    parts = [p for p in (_tikifashion(), _amazon()) if p is not None]
    out = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    return out | {"n_tf": len(parts[0]["y"])}


def _star_edges(labels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    _, first, inv = np.unique(labels, return_index=True, return_inverse=True)
    return np.arange(len(labels)), first[inv]


def split_indices(img: np.ndarray, txt: np.ndarray, seed: int = 0, stores: np.ndarray | None = None):
    n = len(img)
    labels = [near_dup_clusters(img, 0.95), near_dup_clusters(txt, 0.999)]
    if stores is not None:
        labels.append(np.asarray(stores, dtype=str))
    edges = [_star_edges(x) for x in labels]
    rows = np.concatenate([r for r, _ in edges])
    cols = np.concatenate([c for _, c in edges])
    graph = coo_matrix((np.ones(len(rows), dtype=np.int8), (rows, cols)), shape=(n, n))
    groups = connected_components(graph, directed=False)[1]
    return (*group_split(groups, seed=seed), groups)


def split_all(d: dict, seed: int = 0):
    n = d["n_tf"]
    tr, va, te, g = split_indices(d["img"][:n], d["txt"][:n], seed)
    if len(d["y"]) == n:
        return tr, va, te, g
    *parts, ga = split_indices(d["img"][n:], d["txt"][n:], seed, d["store"][n:])
    joined = [np.concatenate([old, new + n]) for old, new in zip((tr, va, te), parts)]
    return (*joined, np.concatenate([g, ga + g.max() + 1]))
