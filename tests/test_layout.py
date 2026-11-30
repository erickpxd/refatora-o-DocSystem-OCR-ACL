"""Reading order and line structure rebuilt from word boxes (no Tesseract needed)."""

from __future__ import annotations

from typing import Any

from ocr_service import layout

CHAR = 12  # pixels per character
SPACE = 14
HEIGHT = 40


def page(
    *rows: list[tuple[str, int]], par: list[int] | None = None, block: list[int] | None = None
) -> dict[str, list[Any]]:
    """Word data as Tesseract returns it: one row per word. A row of ``rows`` is a text line
    that may span the whole page; each item is (text, left)."""
    data: dict[str, list[Any]] = {
        k: [] for k in ("text", "conf", "left", "top", "width", "height", "block_num")
    }
    data.update({"par_num": [], "line_num": []})
    for number, row in enumerate(rows):
        for text, left in row:
            data["text"].append(text)
            data["conf"].append("90")
            data["left"].append(left)
            data["top"].append(number * 70)
            data["width"].append(len(text) * CHAR)
            data["height"].append(HEIGHT)
            data["block_num"].append(block[number] if block else 1)
            data["par_num"].append(par[number] if par else 1)
            data["line_num"].append(number + 1)
    return data


# Wide enough to cross the gutter, as a real heading or footer does.
HEADING = "Annual Operations Summary for the Whole Organisation and All of Its Branches"


def run(data: dict[str, list[Any]]) -> str:
    words = [(i, t) for i, t in enumerate(data["text"]) if t.strip()]
    return layout.assemble(data, words)


def line(text: str, left: int) -> list[tuple[str, int]]:
    out, x = [], left
    for word in text.split():
        out.append((word, x))
        x += len(word) * CHAR + SPACE
    return out


def test_two_columns_read_as_rows_are_split_into_the_left_then_the_right_column() -> None:
    data = page(
        line(HEADING, 100),
        line("Invoice processing", 100) + line("Archive retention", 900),
        line("Each invoice is scanned", 100) + line("Signed contracts are kept", 900),
        line("and matched with its", 100) + line("for ten years and then", 900),
        block=[1, 2, 2, 2],
    )

    assert run(data) == (
        HEADING + "\n\n"
        "Invoice processing\nEach invoice is scanned\nand matched with its\n\n"
        "Archive retention\nSigned contracts are kept\nfor ten years and then"
    )


def test_a_column_that_ends_earlier_stays_in_the_run() -> None:
    data = page(
        line("alpha beta gamma", 100) + line("one two three", 900),
        line("delta epsilon", 100) + line("four five six", 900),
        line("zeta", 100),  # the left column is longer: this line has no gap to the right
    )

    assert run(data) == "alpha beta gamma\ndelta epsilon\nzeta\n\none two three\nfour five six"


def test_text_after_the_columns_comes_after_them() -> None:
    data = page(
        line("left one", 100) + line("right one", 900),
        line("left two", 100) + line("right two", 900),
        line(HEADING, 100),
        block=[1, 1, 2],
    )

    assert run(data).endswith("right one\nright two\n\n" + HEADING)


def test_one_wide_gap_is_a_table_row_not_a_column_layout() -> None:
    data = page(line("Total", 100) + line("42", 900), line("A normal sentence follows.", 100))

    assert run(data) == "Total 42\nA normal sentence follows."


def test_ordinary_word_spacing_never_splits_a_paragraph() -> None:
    data = page(
        line("The quick brown fox jumps over", 100),
        line("the lazy dog and keeps running", 100),
    )

    assert run(data) == "The quick brown fox jumps over\nthe lazy dog and keeps running"


def test_gaps_that_do_not_line_up_are_not_a_gutter() -> None:
    data = page(
        [("one", 100), ("two", 400)],
        [("aaaa", 400), ("bbbb", 470), ("cccc", 900)],
    )

    assert run(data) == "one two\naaaa bbbb cccc"


def test_paragraphs_get_a_blank_line_and_lines_a_newline() -> None:
    data = page(
        line("first paragraph line one", 100),
        line("first paragraph line two", 100),
        line("second paragraph", 100),
        par=[1, 1, 2],
    )

    assert run(data) == ("first paragraph line one\nfirst paragraph line two\n\nsecond paragraph")


def test_without_boxes_the_line_numbers_alone_give_the_breaks() -> None:
    data = page(line("a b", 0), line("c d", 0))
    for key in ("left", "top", "width", "height"):
        del data[key]

    assert run(data) == "a b\nc d"


def test_without_any_position_data_the_words_are_joined_by_spaces() -> None:
    data = {"text": ["a", "b"], "conf": ["90", "80"]}

    assert layout.assemble(data, [(0, "a"), (1, "b")]) == "a b"


def test_no_words_gives_empty_text() -> None:
    assert layout.assemble(page(), []) == ""
