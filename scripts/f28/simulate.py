import random

from app.core.f28.market import assess

RUNS = 400
PEERS = 20
WINDOW = 30


def _product(views: int, rate: float, rng: random.Random) -> dict:
    carts = sum(rng.random() < rate * 5 for _ in range(views))
    orders = sum(rng.random() < 0.2 for _ in range(carts))
    return {"views": views, "carts": carts, "orders": orders, "age_days": 60}


def _old_rule(me: dict, peers: list[dict]) -> bool:
    if me["views"] < 30:
        return False
    cat = sum(p["orders"] for p in peers) / max(1, sum(p["views"] for p in peers))
    return cat > 0 and (me["orders"] / me["views"]) / cat <= 0.8


def trial(views: int, cat_rate: float, ratio: float, rng: random.Random) -> tuple[bool, bool]:
    peers = [_product(rng.randint(100, 600), cat_rate, rng) for _ in range(PEERS)]
    me = _product(views, cat_rate * ratio, rng)
    return assess(me, peers, WINDOW)["state"] == "low_conversion", _old_rule(me, peers)


def run(seed: int = 0) -> None:
    rng = random.Random(seed)
    print("views | bắt đúng (mới / cũ) | báo nhầm (mới / cũ)")
    for views in (30, 60, 150, 300, 600):
        hit_new = hit_old = fa_new = fa_old = 0
        for _ in range(RUNS):
            n, o = trial(views, 0.02, 0.4, rng)
            hit_new, hit_old = hit_new + n, hit_old + o
            n, o = trial(views, 0.02, 1.0, rng)
            fa_new, fa_old = fa_new + n, fa_old + o
        print(f"{views:5} | {hit_new / RUNS:6.1%} / {hit_old / RUNS:6.1%} | {fa_new / RUNS:6.1%} / {fa_old / RUNS:6.1%}")


if __name__ == "__main__":
    run()
