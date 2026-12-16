import json
import re
from functools import lru_cache

from app.core.f29.paths import DATA as _DATA

from .normalize import canon, fold, norm, plain, same

_LEXICON = json.loads((_DATA / "lexicon.json").read_text("utf-8"))
_CLASSES = json.loads((_DATA / "materials.json").read_text("utf-8"))
_RULES = json.loads((_DATA / "material_rules.json").read_text("utf-8"))


def _phrase(text) -> tuple[str, ...]:
    return tuple(norm(text).split())


TERM_CLASS = {" ".join(_phrase(t)): c for c, ts in _CLASSES.items() for t in ts}
VOCAB = tuple(sorted(dict.fromkeys([" ".join(_phrase(t)) for t in _LEXICON["material"]] + list(TERM_CLASS)),
               key=lambda t: -len(t.split())))
FAMILY = {" ".join(_phrase(t)): f for f, ts in _RULES["families"].items() for t in ts}
AMBIGUOUS = set(_RULES["ambiguous"])
CONTEXT = [tuple(c.split()) for c in _RULES["context"]]
EXCLUDE = tuple(" ".join(_phrase(e)) for e in _RULES["exclude"])
GARMENT = tuple(" ".join(_phrase(g)) for g in _RULES["garment"])
NEGATIONS = [norm(n) for n in _RULES["negations"]]
STRICT = {norm(n) for n in _RULES["negation_strict"]}
NOT_NEGATING = [norm(n) for n in _RULES["not_negating_next"]]
GENERIC = {" ".join(_phrase(g)) for g in _RULES["generic_declared"]}
LOOKALIKE = ("màu", "vân", "giả")
WEAVES = {"thun", "ren", "kaki", "jean", "denim", "nhung", "voan", "chiffon", "kate", "canvas", "nỉ", "dạ", "da pu", "simili"}
FIBERS = {"cotton", "polyester", "spandex", "lụa", "len", "linen", "lanh", "đũi"}
_SPLIT = re.compile(r"(?<!\d)[.,](?!\d)|[!?;\n|()]")


def clauses(text) -> list[list[str]]:
    return [toks for part in _SPLIT.split(canon(text)) if (toks := norm(part).split())]


def _eq(token: str, word: str, loose: bool) -> bool:
    return same(token, word) if loose else token == word


def _at(tokens, i: int, words, loose: bool = True) -> bool:
    return i + len(words) <= len(tokens) and all(_eq(t, w, loose) for t, w in zip(tokens[i:i + len(words)], words))


@lru_cache(maxsize=64)
def _index(terms: tuple) -> dict:
    idx: dict = {}
    for rank, term in enumerate(terms):
        words = tuple(term.split())
        idx.setdefault(fold(words[0]), []).append((rank, term, words))
    return idx


def _candidates(tokens, terms: tuple, exact: bool, loose: bool) -> list:
    idx, out = _index(terms), []
    for i, t in enumerate(tokens):
        for rank, term, words in idx.get(fold(t), ()):
            if (tuple(tokens[i:i + len(words)]) == words) if exact else _at(tokens, i, words, loose):
                out.append((rank, i, term, words))
    return sorted(out)


def _covered(tokens, phrases: tuple, loose: bool) -> set[int]:
    return {k for _, i, _, words in _candidates(tokens, phrases, False, loose) for k in range(i, i + len(words))}


def _has_context(tokens, i: int) -> bool:
    before = [fold(t) for t in tokens[max(0, i - 2):i]]
    return any(tuple(before[j:j + len(c)]) == c for c in CONTEXT for j in range(len(before) - len(c) + 1))


def _is_negation(token: str, loose: bool) -> bool:
    return any(token == n if n in STRICT else _eq(token, n, loose) for n in NEGATIONS)


def _negated(tokens, i: int, loose: bool) -> bool:
    for j in range(max(0, i - 3), i):
        if _is_negation(tokens[j], loose) and not (j + 1 < i and any(_eq(tokens[j + 1], w, loose) for w in NOT_NEGATING)):
            return True
    return False


def _lookalike(tokens, i: int, loose: bool) -> bool:
    return i > 0 and any(_eq(tokens[i - 1], w, loose) for w in LOOKALIKE)


def _fake(tokens, i: int, n: int, loose: bool) -> bool:
    return i + n < len(tokens) and _eq(tokens[i + n], "giả", loose)


def _scan(tokens, terms, gate: bool, drop: set[int], loose: bool) -> list[tuple[int, str]]:
    used, hits = set(drop), []
    for exact in (True, False):
        for _, i, term, words in _candidates(tokens, terms, exact, loose):
            span = set(range(i, i + len(words)))
            if span & used:
                continue
            if gate and len(words) == 1 and fold(words[0]) in AMBIGUOUS and plain(tokens[i]) and not _has_context(tokens, i):
                continue
            used |= span
            if _negated(tokens, i, loose) or (gate and _lookalike(tokens, i, loose)):
                continue
            if gate and _fake(tokens, i, len(words), loose):
                if TERM_CLASS.get(term) == "da_that":
                    hits.append((i, "giả da"))
                continue
            hits.append((i, term))
    return sorted(hits)


def _find(text, terms, gate: bool, garment: bool = False) -> list[str]:
    found = []
    for tokens in clauses(text):
        loose = all(plain(t) for t in tokens)
        drop = _covered(tokens, EXCLUDE + (GARMENT if garment else ()), loose)
        found += [t for _, t in _scan(tokens, terms, gate, drop, loose)]
    return list(dict.fromkeys(found))


def materials(text, garment: bool = False) -> list[str]:
    return _find(text, VOCAB, True, garment)


def material_classes(text) -> list[str]:
    return list(dict.fromkeys(TERM_CLASS[t] for t in materials(text) if t in TERM_CLASS))


def phrases(text, terms) -> list[str]:
    ordered = tuple(sorted(dict.fromkeys(" ".join(_phrase(t)) for t in terms), key=lambda t: -len(t.split())))
    hits = set(_find(text, ordered, False))
    return [t for t in terms if " ".join(_phrase(t)) in hits]


def family(term: str) -> str:
    key = " ".join(_phrase(term))
    return FAMILY.get(key) or TERM_CLASS.get(key) or key


def _specific(terms) -> set[str]:
    return {" ".join(_phrase(t)) for t in terms} - GENERIC - {""}


def compatible(a_terms, b_terms) -> bool:
    a, b = _specific(a_terms), _specific(b_terms)
    if not a or not b or {family(t) for t in a} & {family(t) for t in b}:
        return True
    core_a, core_b = a - WEAVES, b - WEAVES
    if core_a and core_b:
        return False
    return any((x in WEAVES and y in FIBERS) or (x in FIBERS and y in WEAVES) for x in a for y in b)
