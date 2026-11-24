"""Statistics and scoring used by the benchmark scripts."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import bench_lib  # noqa: E402


def test_percentiles_interpolate_like_numpy_linear() -> None:
    values = [1.0, 2.0, 3.0, 4.0, 5.0]

    assert bench_lib.percentile(values, 50) == 3.0
    assert bench_lib.percentile(values, 95) == pytest.approx(4.8)
    assert bench_lib.percentile(values, 0) == 1.0
    assert bench_lib.percentile(values, 100) == 5.0
    assert bench_lib.percentile([7.0], 95) == 7.0
    assert bench_lib.percentile([5.0, 1.0, 3.0], 50) == 3.0  # unsorted input


def test_a_percentile_of_nothing_is_an_error() -> None:
    with pytest.raises(ValueError):
        bench_lib.percentile([], 50)


def test_summary_has_the_reported_statistics() -> None:
    summary = bench_lib.summarize([0.5, 1.0, 1.5, 2.0])

    assert summary["n"] == 4 and summary["min"] == 0.5 and summary["max"] == 2.0
    assert summary["p50"] == pytest.approx(1.25) and summary["mean"] == pytest.approx(1.25)
    assert bench_lib.summarize([]) == {}


def test_word_f1_is_perfect_for_the_same_words_in_any_order() -> None:
    assert bench_lib.word_f1("The quick fox", "fox THE quick.") == 100.0


def test_word_f1_penalises_missing_and_invented_words() -> None:
    assert bench_lib.word_f1("a b c d", "a b") == pytest.approx(66.7)  # recall 50, precision 100
    assert bench_lib.word_f1("a b", "a b x y") == pytest.approx(66.7)  # recall 100, precision 50
    assert bench_lib.word_f1("a b", "x y") == 0.0
    assert bench_lib.word_f1("", "") == 100.0


def test_order_similarity_notices_a_wrong_reading_order() -> None:
    assert bench_lib.order_similarity("a b c d", "a b c d") == 100.0
    assert bench_lib.order_similarity("a b c d", "c d a b") < 100.0


def test_order_similarity_is_skipped_for_long_texts() -> None:
    long_text = " ".join(["word"] * (bench_lib.ORDER_SIM_MAX_WORDS + 1))

    assert bench_lib.order_similarity(long_text, long_text) is None


def test_formatting_helpers() -> None:
    assert bench_lib.fmt(1.2345) == "1.23" and bench_lib.fmt(None) == "n/a"
    assert bench_lib.fmt(2.0, 1, " s") == "2.0 s"
    assert bench_lib.markdown_table(["a", "b"], [[1, 2]]) == "| a | b |\n| --- | --- |\n| 1 | 2 |"
