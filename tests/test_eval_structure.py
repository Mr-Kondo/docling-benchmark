"""構造の指標（U-09〜U-11）。"""

import pytest

from docling_benchmark.evaluation.structure import (
    cell_f1,
    iou,
    layout_scores,
    match_boxes,
    reading_order_score,
    table_scores,
    teds,
)


def el(text="", bbox=None, table=None, type="text"):
    return {"type": type, "text": text, "bbox": bbox, "table": table}


def table(rows, col_span=1):
    cells = [
        {"row": r, "col": c, "row_span": 1, "col_span": col_span, "text": t}
        for r, row in enumerate(rows)
        for c, t in enumerate(row)
    ]
    return {"num_rows": len(rows), "num_cols": len(rows[0]) * col_span, "cells": cells}


def tbl(rows, bbox=(0.1, 0.1, 0.9, 0.5)):
    return el(table=table(rows), type="table", bbox=list(bbox) if bbox else None)


ROWS = [["品名", "価格"], ["ペン", "100"]]


def test_identical_tables_score_one():
    assert teds(table(ROWS), table(ROWS)) == 1.0
    assert cell_f1(table(ROWS), table(ROWS)) == 1.0


def test_teds_counts_nodes_without_the_table_root():
    # tr, td, td の3ノードのうち、1つの td の文字が違う。
    assert teds(table([["a", "c"]]), table([["a", "b"]])) == pytest.approx(1 - 1 / 3)


def test_one_different_cell_lowers_both_table_metrics():
    other = [["品名", "価格"], ["ペン", "200"]]
    assert teds(table(other), table(ROWS)) < 1.0
    assert cell_f1(table(other), table(ROWS)) == 0.75


def test_a_different_column_span_costs_the_whole_cell():
    assert teds(table([["a"]], col_span=2), table([["a"]])) == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("pred", "gt", "expected"),
    [
        ([], [tbl(ROWS)], (None, 0.0, 0.0, 0.0)),
        ([tbl(ROWS), tbl(ROWS, bbox=(0.1, 0.6, 0.9, 0.9))], [tbl(ROWS)], (0.5, 1.0, 1.0, 1.0)),
        ([tbl(ROWS, bbox=(0.1, 0.6, 0.9, 0.9))], [tbl(ROWS)], (0.0, 0.0, 0.0, 0.0)),
        ([tbl(ROWS)], [el("本文", [0.1, 0.1, 0.9, 0.5])], (0.0, None, None, None)),
        ([tbl(ROWS, bbox=None)], [tbl(ROWS)], (1.0, 1.0, 1.0, 1.0)),
    ],
)
def test_table_scores(pred, gt, expected):
    scores = table_scores(pred, gt)
    assert (scores["precision"], scores["recall"], scores["teds"], scores["cell_f1"]) == expected


def test_iou_boundary_is_inclusive():
    assert iou([0, 0, 1, 1], [0, 0, 1, 0.5]) == 0.5
    assert match_boxes([[0, 0, 1, 1]], [[0, 0, 1, 0.5]]) == [(0, 0, 0.5)]
    assert match_boxes([[0, 0, 1, 1]], [[0, 0, 1, 0.49]]) == []


def test_layout_separates_detection_from_classification():
    scores = layout_scores([el("a", [0, 0, 1, 0.5], type="title")], [el("a", [0, 0, 1, 0.5])])
    assert scores == {"detection_f1": 1.0, "classification_f1": 0.0, "mean_iou": 1.0}


def test_layout_counts_a_prediction_without_a_box_as_a_false_positive():
    scores = layout_scores([el("a", [0, 0, 1, 0.5]), el("b")], [el("a", [0, 0, 1, 0.5])])
    assert scores["detection_f1"] == pytest.approx(2 / 3)


def test_layout_is_not_evaluated_without_any_element():
    assert layout_scores([], []) == {"detection_f1": None, "classification_f1": None, "mean_iou": None}


GT_ORDER = [el("first paragraph"), tbl(ROWS, bbox=None), el("third paragraph here")]


def test_reading_order_matches_tables_by_their_cell_text():
    assert reading_order_score(GT_ORDER, GT_ORDER) == 1.0
    assert reading_order_score(GT_ORDER[::-1], GT_ORDER) == 0.0


def test_reading_order_needs_two_matches():
    assert reading_order_score([el("first paragraph"), el("zzzz")], GT_ORDER) is None
