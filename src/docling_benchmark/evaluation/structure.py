"""構造の指標: レイアウト、読み順、表（評価の規則の版 2）。"""

from collections import Counter

from apted import APTED, Config
from rapidfuzz import fuzz
from rapidfuzz.distance import Levenshtein

from .text import cell_text, normalize, ordered

_NO_TABLE = {"num_rows": 0, "num_cols": 0, "cells": []}


def iou(a: list[float], b: list[float]) -> float:
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    inter = width * height
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def _greedy(scored: list[tuple]) -> list[tuple]:
    """(点, i, j) を点の大きい順に1対1にする。同点は出現順。"""
    used_i, used_j, pairs = set(), set(), []
    for score, i, j in sorted(scored, key=lambda s: (-s[0], s[1], s[2])):
        if i not in used_i and j not in used_j:
            used_i.add(i)
            used_j.add(j)
            pairs.append((i, j, score))
    return pairs


def match_boxes(pred: list, gt: list, threshold: float = 0.5) -> list[tuple]:
    """IoU の大きい順の1対1。bbox が None の枠は対応しない。"""
    scored = [(iou(p, g), i, j) for i, p in enumerate(pred) if p for j, g in enumerate(gt) if g]
    return _greedy([s for s in scored if s[0] >= threshold])


def layout_scores(pred: list[dict], gt: list[dict]) -> dict:
    gt = [e for e in gt if e.get("bbox")]
    pairs = match_boxes([e.get("bbox") for e in pred], [e["bbox"] for e in gt])
    total = len(pred) + len(gt)  # bbox の無い予測は、誤検出として残る。
    same = sum(pred[i]["type"] == gt[j]["type"] for i, j, _ in pairs)
    return {
        "detection_f1": 2 * len(pairs) / total if total else None,
        "classification_f1": 2 * same / total if total else None,
        "mean_iou": sum(s for _, _, s in pairs) / len(pairs) if pairs else None,
    }


def _order_text(element: dict) -> str:
    table = element.get("table")
    return normalize(cell_text(table) if table else element.get("text", ""))


def reading_order_score(pred: list[dict], gt: list[dict]) -> float | None:
    """対応した要素の組のうち、順序が正解と同じ組の割合。"""
    pred_texts = [_order_text(e) for e in ordered(pred)]
    gt_texts = [_order_text(e) for e in ordered(gt)]
    scored = [
        (fuzz.ratio(p, g), i, j) for i, p in enumerate(pred_texts) if p for j, g in enumerate(gt_texts) if g
    ]
    matched = sorted(_greedy([s for s in scored if s[0] >= 70]), key=lambda m: m[1])
    order = [i for i, _, _ in matched]
    n = len(order)
    if n < 2:
        return None
    return sum(order[a] < order[b] for a in range(n) for b in range(a + 1, n)) / (n * (n - 1) / 2)


def _cells(table: dict) -> Counter:
    return Counter(
        (c["row"], c["col"], c["row_span"], c["col_span"], normalize(c["text"])) for c in table["cells"]
    )


def cell_f1(pred: dict, gt: dict) -> float:
    a, b = _cells(pred), _cells(gt)
    total = sum(a.values()) + sum(b.values())
    return 2 * sum((a & b).values()) / total if total else 1.0


class _Node:
    def __init__(self, tag, children=(), span=(1, 1), text=""):
        self.tag, self.children, self.span, self.text = tag, list(children), span, text


def _tree(table: dict) -> tuple[_Node, int]:
    """table、tr、td の木と、根を除くノード数（PubTabNet と同じ数え方）。"""
    rows = []
    for row in range(table["num_rows"]):
        cells = sorted((c for c in table["cells"] if c["row"] == row), key=lambda c: c["col"])
        tds = [_Node("td", span=(c["col_span"], c["row_span"]), text=normalize(c["text"])) for c in cells]
        rows.append(_Node("tr", tds))
    return _Node("table", rows), len(rows) + sum(len(r.children) for r in rows)


class _Costs(Config):
    def rename(self, a, b):
        if a.tag != b.tag or a.span != b.span:
            return 1.0
        if a.tag == "td" and (a.text or b.text):
            return Levenshtein.distance(a.text, b.text) / max(len(a.text), len(b.text))
        return 0.0

    def children(self, node):
        return node.children


def teds(pred: dict, gt: dict) -> float:
    a, n_a = _tree(pred)
    b, n_b = _tree(gt)
    nodes = max(n_a, n_b)
    return 1.0 - APTED(a, b, _Costs()).compute_edit_distance() / nodes if nodes else 1.0


def table_scores(pred: list[dict], gt: list[dict]) -> dict:
    """1ページの表の検出と構造。対応の無い正解の表は TEDS とセル F1 が 0。"""
    pred = [e for e in ordered(pred) if e["type"] == "table"]
    gt = [e for e in ordered(gt) if e["type"] == "table"]
    pairs = {i: j for i, j, _ in match_boxes([e.get("bbox") for e in pred], [e.get("bbox") for e in gt])}
    rest = [j for j in range(len(gt)) if j not in pairs.values()]
    for i, element in enumerate(pred):
        if i in pairs:
            continue
        # bbox の無い表は、残りと出現順に対応させる。
        j = next((j for j in rest if not (element.get("bbox") and gt[j].get("bbox"))), None)
        if j is not None:
            pairs[i] = j
            rest.remove(j)
    matched = {j: i for i, j in pairs.items()}
    scores = []
    for j, element in enumerate(gt):
        if j in matched:
            a, b = pred[matched[j]].get("table") or _NO_TABLE, element.get("table") or _NO_TABLE
            scores.append((teds(a, b), cell_f1(a, b)))
        else:
            scores.append((0.0, 0.0))
    return {
        "precision": len(pairs) / len(pred) if pred else None,
        "recall": len(pairs) / len(gt) if gt else None,
        "teds": sum(s[0] for s in scores) / len(gt) if gt else None,
        "cell_f1": sum(s[1] for s in scores) / len(gt) if gt else None,
    }
