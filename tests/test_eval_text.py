"""文字の指標（U-05〜U-08）。"""

import pytest

from docling_benchmark.evaluation.text import (
    cer,
    field_scores,
    normalize,
    numbers_prf,
    omission_and_hallucination,
    page_text,
    tokenize,
    wer,
)


def el(text="", bbox=None, table=None, type="text"):
    return {"type": type, "text": text, "bbox": bbox, "table": table}


def table(rows):
    cells = [
        {"row": r, "col": c, "row_span": 1, "col_span": 1, "text": t}
        for r, row in enumerate(rows)
        for c, t in enumerate(row)
    ]
    return {"num_rows": len(rows), "num_cols": len(rows[0]), "cells": cells}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ＡＢＣ　１２３", "ABC 123"),
        ("御 見積 書", "御見積書"),
        ("hello   world\n\nfoo", "hello world foo"),
        ("a\u200bb\ufeff", "ab"),
        ("10\u301c20 \u22125", "10~20 -5"),
        ("価格 100 円", "価格100円"),
    ],
)
def test_normalize(raw, expected):
    assert normalize(raw) == expected


def test_tokenize_splits_japanese_per_character_and_other_text_per_word():
    assert tokenize("ABC社 total 5") == ["ABC", "社", "total", "5"]


def test_page_text_joins_elements_in_order_and_cells_by_row_and_column():
    elements = [el("見出し"), el(table=table([["a", "b"], ["c", ""]]), type="table")]
    assert page_text(elements) == "見出し\na b c"


def test_cer_and_wer():
    assert cer("abcd", "abed") == 0.25
    assert wer("a b c", "a x c") == pytest.approx(1 / 3)
    assert wer("見積書", "見積表") == pytest.approx(1 / 3)


def test_cer_and_wer_are_not_evaluated_for_an_empty_reference():
    assert cer("", "x") is None
    assert wer(" ", "x") is None


@pytest.mark.parametrize(
    ("reference", "hypothesis", "expected"),
    [
        ("a b c", "c b a", (0.0, 0.0)),
        ("a b", "a b c", (0.0, pytest.approx(1 / 3))),
        ("a b c", "a b", (pytest.approx(1 / 3), 0.0)),
        ("", "x y", (None, 1.0)),
        ("x", "", (1.0, None)),
    ],
)
def test_omission_and_hallucination(reference, hypothesis, expected):
    assert omission_and_hallucination(reference, hypothesis) == expected


def test_numbers_ignore_thousands_separators():
    assert numbers_prf("合計 1,500円 1,234,567", "合計1500円 1234567") == {
        "precision": 1.0,
        "recall": 1.0,
        "f1": 1.0,
    }


def test_numbers_do_not_join_a_comma_followed_by_a_space():
    assert numbers_prf("1, 2", "12") == {"precision": 0.0, "recall": 0.0, "f1": 0.0}


def test_numbers_are_not_evaluated_without_any_number():
    assert numbers_prf("abc", "def") == {"precision": None, "recall": None, "f1": None}


@pytest.mark.parametrize(
    ("reference", "hypothesis", "f1"),
    [
        ("値引き -1,500 円", "値引き 1,500 円", 0.0),
        ("-40〜150 ℃", "40〜150 ℃", 0.5),
        ("△1,500", "-1,500", 1.0),
        ("▲ 1,500", "\u22121,500", 1.0),
        ("USD△1,500", "-1,500", 1.0),
        ("USD△1,500", "1,500", 0.0),
        ("9時-17時", "9時〜17時", 1.0),
        ("1,500円-2,000円", "1500円〜2000円", 1.0),
        ("3ヶ月-6ヶ月", "3ヶ月〜6ヶ月", 1.0),
        ("9時30分-17時30分", "9時30分〜17時30分", 1.0),
        ("9時30分-17時", "9時30分〜17時", 1.0),
        ("500円-1万円", "500円〜1万円", 1.0),
        ("30分-1時間", "30分〜1時間", 1.0),
        ("2025年 -1,500円", "2025年 1,500円", 0.5),
        ("2025年-1,500円", "2025年1,500円", 1.0),  # 空白が無ければ範囲とみなす（仕様の制限）
        ("10,000円 -500円", "10,000円 500円", 0.5),
        ("2026-12-27 型番 A-12 電話 03-1234 10%-20", "2026 12 27 型番 A 12 電話 03 1234 10 20", 1.0),
    ],
)
def test_numbers_keep_the_minus_sign(reference, hypothesis, f1):
    assert numbers_prf(reference, hypothesis)["f1"] == f1


@pytest.mark.parametrize(
    ("value", "text", "recall"),
    [
        ("56,400", "合計 -56,400 円", 0.0),
        ("56,400", "合計 △56,400 円", 0.0),
        ("-56,400", "合計 △ 56,400 円", 1.0),
        ("12", "型番 A-12", 1.0),
        ("-12", "型番 A-12", 0.0),
        ("-20", "電圧 10-20 V", 0.0),
        ("20", "電圧 10-20 V", 1.0),
        ("17時", "営業時間 9時-17時", 1.0),
        ("17時", "営業時間 9時30分-17時", 1.0),
        ("12月", "期間 10月-12月", 1.0),
        ("-1,500円", "2025年 -1,500円", 1.0),
        ("-500円", "10,000円 -500円", 1.0),
        ("-1,500", "合計 -1,500.25 円", 0.0),
        ("1,500", "合計 1,500.25 円", 0.0),
        ("25", "合計 1,500.25 円", 0.0),
        ("-20〜60 ℃", "周囲温度 -20〜60 ℃、相対湿度 85%", 1.0),
    ],
)
def test_field_values_keep_the_minus_sign(value, text, recall):
    assert field_scores([{"key": "合計", "value": value}], [el(text)])["value_recall"] == recall


FIELD = [{"key": "合計", "value": "56,400"}]


@pytest.mark.parametrize(
    ("elements", "value_recall", "pair_recall"),
    [
        ([el("合計 56,400 円")], 1.0, 1.0),
        ([el(table=table([["合計", "56400"]]), type="table")], 1.0, 1.0),
        ([el("合計", [0.1, 0.1, 0.2, 0.12]), el("56,400", [0.5, 0.1, 0.6, 0.12])], 1.0, 1.0),
        ([el("合計", [0.1, 0.1, 0.2, 0.12]), el("56,400", [0.1, 0.3, 0.2, 0.32])], 1.0, 0.0),
        ([el("合計\n小計 56,400")], 1.0, 0.0),
        ([el("合計\n小計 56,400", [0.1, 0.1, 0.2, 0.2]), el("備考", [0.5, 0.1, 0.6, 0.2])], 1.0, 0.0),
        ([el("合計\r小計 56,400")], 1.0, 0.0),
        ([el("合計\r小計 56,400", [0.1, 0.1, 0.2, 0.2]), el("備考", [0.5, 0.1, 0.6, 0.2])], 1.0, 0.0),
        ([el("合計 156400")], 0.0, 0.0),
    ],
)
def test_field_scores(elements, value_recall, pair_recall):
    assert field_scores(FIELD, elements) == {"value_recall": value_recall, "pair_recall": pair_recall}


def test_fields_are_not_evaluated_when_there_are_none():
    assert field_scores([], [el("x")]) == {"value_recall": None, "pair_recall": None}
