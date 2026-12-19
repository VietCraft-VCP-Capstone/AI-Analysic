def num_vi(x: float) -> str:
    s = f"{x:,.1f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return s[:-2] if s.endswith(",0") else s
