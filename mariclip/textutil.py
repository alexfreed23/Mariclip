"""Чисті функції без Windows і Tk: пошук без урахування розкладки, «одним рядком»,
порівняння версій. Легко тестуються."""
from __future__ import annotations

import re

# Клавіші англійської (QWERTY) і української (ЙЦУКЕН) розкладок — у тому самому порядку.
_EN = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`"
_UK = "йцукенгшщзхїфівапролджєячсмитьбю'"
EN_TO_UK = str.maketrans(_EN, _UK)
UK_TO_EN = str.maketrans(_UK, _EN)


def layout_variants(query: str) -> list[str]:
    """Запит як є + той самий набір клавіш в іншій розкладці: «ghbdsn» → «привіт», «руддщ» → «hello»."""
    q = query.lower()
    out = [q]
    for table in (EN_TO_UK, UK_TO_EN):
        v = q.translate(table)
        if v not in out:
            out.append(v)
    return out


def parse_query(query: str) -> tuple[list[str], str]:
    """«@chrome звіт» → (варіанти «звіт», «chrome»): слово з @ — фільтр за програмою-джерелом."""
    app = ""
    words = []
    for w in query.strip().split():
        if w.startswith("@") and len(w) > 1 and not app:
            app = w[1:].lower()
        else:
            words.append(w)
    rest = " ".join(words)
    return (layout_variants(rest) if rest else []), app


def matches(text: str, app: str, variants: list[str], app_filter: str = "") -> bool:
    if app_filter and app_filter not in (app or "").lower():
        return False
    if not variants:
        return True
    low = text.lower()
    return any(v in low for v in variants)


def one_line(text: str) -> str:
    """Без переносів рядків і табуляцій: усі пробільні послідовності → один пробіл."""
    return re.sub(r"\s+", " ", text).strip()


def version_tuple(v: str) -> tuple[int, ...]:
    """«v2.10.1» → (2, 10, 1); нечислові хвости ігноруються."""
    nums = re.findall(r"\d+", (v or "").split("-", 1)[0])
    return tuple(int(n) for n in nums[:4]) or (0,)


def is_newer(remote: str, local: str) -> bool:
    return version_tuple(remote) > version_tuple(local)
