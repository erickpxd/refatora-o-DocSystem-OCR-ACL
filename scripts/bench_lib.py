"""Statistics, scoring and report helpers shared by the benchmark scripts (stdlib only).

Used by ``bench_run.py`` (inside the Paperless image, Python 3.14), ``bench_report.py``
(on the host) and the tests, so it must stay dependency-free.
"""

from __future__ import annotations

import difflib
import math
import re
from collections import Counter
from collections.abc import Iterable
from collections.abc import Sequence

ORDER_SIM_MAX_WORDS = 1500  # SequenceMatcher is quadratic; longer texts only get the F1


def words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


def word_f1(expected: str, got: str) -> float:
    """Word-level F1 (percent), ignoring order: how much of the text was found, and how
    much of what was found is real. Cheap enough for 10-page documents."""
    want, have = Counter(words(expected)), Counter(words(got))
    if not want and not have:
        return 100.0
    hits = sum((want & have).values())
    if hits == 0:
        return 0.0
    precision, recall = hits / sum(have.values()), hits / sum(want.values())
    return round(100 * 2 * precision * recall / (precision + recall), 1)


def order_similarity(expected: str, got: str) -> float | None:
    """Percent similarity of the word sequences (a wrong reading order lowers it).

    None for long texts, where the quadratic matcher would dominate the run.
    """
    want, have = words(expected), words(got)
    if len(want) > ORDER_SIM_MAX_WORDS or len(have) > ORDER_SIM_MAX_WORDS:
        return None
    return round(100 * difflib.SequenceMatcher(None, want, have, autojunk=False).ratio(), 1)


def percentile(values: Sequence[float], q: float) -> float:
    """The q-quantile (0-100) by linear interpolation; the method numpy calls 'linear'."""
    if not values:
        raise ValueError("percentile of nothing")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * q / 100
    low, high = math.floor(rank), math.ceil(rank)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def summarize(latencies: Iterable[float]) -> dict[str, float]:
    values = list(latencies)
    if not values:
        return {}
    return {
        "n": len(values),
        "min": min(values),
        "p50": percentile(values, 50),
        "p95": percentile(values, 95),
        "max": max(values),
        "mean": sum(values) / len(values),
    }


def fmt(value: float | None, digits: int = 2, unit: str = "") -> str:
    if value is None:
        return "n/a"
    return f"{value:.{digits}f}{unit}"


def markdown_table(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)
