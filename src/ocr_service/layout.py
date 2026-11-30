"""Rebuilds readable text from Tesseract's word boxes: lines, paragraphs, columns.

Tesseract returns words with the block, paragraph and line it assigned and a
bounding box. Joining them with single spaces throws that structure away, and on a
page with columns it is worse than lossy: Tesseract often reads the page *row by
row*, so one "line" spans the gutter and the columns interleave
("Invoice processing Archive retention / Each invoice is scanned Signed contracts...").
A search for the phrase "Each invoice is scanned" then finds nothing.

This module (used only with ``OCR_TEXT_LAYOUT=true``):

1. keeps Tesseract's line, paragraph and block breaks (``\\n`` and a blank line);
2. detects a column gutter in those lines and reads the left column to its end
   before the right one.

A gutter is a wide gap (:data:`GUTTER_HEIGHTS` times the median word height, far
more than any word space) at the same x position in at least :data:`MIN_ROWS`
consecutive lines. Lines that sit entirely on one side of it (a short last line of
a column) stay in the run; a line that crosses it (a heading, a footer) ends it.
Without word boxes the text is assembled from the line numbers alone.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

GUTTER_HEIGHTS = 2.5
MIN_ROWS = 2


@dataclass(slots=True)
class _Word:
    text: str
    left: int
    right: int
    height: int


@dataclass(slots=True)
class _Line:
    words: list[_Word]
    block: int
    par: int

    def gaps(self, minimum: float) -> list[tuple[int, int]]:
        found = []
        for before, after in zip(self.words, self.words[1:], strict=False):
            if after.left - before.right >= minimum:
                found.append((before.right, after.left))
        return found


def _lines(data: Mapping[str, Sequence[Any]], words: Sequence[tuple[int, str]]) -> list[_Line]:
    boxes = all(k in data for k in ("left", "width", "height"))
    lines: list[_Line] = []
    last_key: tuple[int, int, int] | None = None
    for index, text in words:
        key = (data["block_num"][index], data["par_num"][index], data["line_num"][index])
        word = (
            _Word(
                text,
                data["left"][index],
                data["left"][index] + data["width"][index],
                data["height"][index],
            )
            if boxes
            else _Word(text, 0, 0, 0)
        )
        if key != last_key:
            lines.append(_Line([], key[0], key[1]))
            last_key = key
        lines[-1].words.append(word)
    return lines


def _contains(gap: tuple[int, int], x: float) -> bool:
    return gap[0] <= x <= gap[1]


def _fits(line: _Line, x: float, minimum: float) -> bool:
    """Part of a column run around the gutter at ``x``: spans it or sits on one side."""
    if any(_contains(gap, x) for gap in line.gaps(minimum)):
        return True
    return all(w.right < x for w in line.words) or all(w.left > x for w in line.words)


def _column_runs(lines: list[_Line], minimum: float) -> list[tuple[int, int, float]]:
    """(first line, last line, gutter x) of every run of lines read as two columns."""
    runs: list[tuple[int, int, float]] = []
    claimed = -1
    for seed, line in enumerate(lines):
        if seed <= claimed:
            continue
        for gap in line.gaps(minimum):
            x = (gap[0] + gap[1]) / 2
            first = seed
            while first - 1 > claimed and _fits(lines[first - 1], x, minimum):
                first -= 1
            last = seed
            while last + 1 < len(lines) and _fits(lines[last + 1], x, minimum):
                last += 1
            spanning = sum(
                any(_contains(g, x) for g in lines[i].gaps(minimum)) for i in range(first, last + 1)
            )
            if spanning >= MIN_ROWS:
                runs.append((first, last, x))
                claimed = last
                break
    return runs


def assemble(data: Mapping[str, Sequence[Any]], words: Sequence[tuple[int, str]]) -> str:
    """The text of one page; ``words`` are (row index, text) of the non-empty word rows."""
    if not all(k in data for k in ("block_num", "par_num", "line_num")):
        return " ".join(text for _, text in words)
    lines = _lines(data, words)
    heights = [w.height for line in lines for w in line.words if w.height > 0]
    minimum = GUTTER_HEIGHTS * statistics.median(heights) if heights else float("inf")

    # Output lines as (text, (block, par) key); a column gets a key of its own.
    ordered: list[tuple[str, tuple[int, int]]] = []
    runs = {first: (last, x) for first, last, x in _column_runs(lines, minimum)}
    position = 0
    run_id = 0
    while position < len(lines):
        if position in runs:
            last, x = runs[position]
            run_id += 1
            block = lines[position : last + 1]
            for side in (0, 1):
                for line in block:
                    mine = [w.text for w in line.words if (w.right < x) == (side == 0)]
                    if mine:
                        ordered.append((" ".join(mine), (-run_id, side)))
            position = last + 1
        else:
            line = lines[position]
            ordered.append((" ".join(w.text for w in line.words), (line.block, line.par)))
            position += 1

    pieces: list[str] = []
    previous: tuple[int, int] | None = None
    for text, key in ordered:
        if previous is not None:
            pieces.append("\n" if key == previous else "\n\n")
        pieces.append(text)
        previous = key
    return "".join(pieces).strip()
