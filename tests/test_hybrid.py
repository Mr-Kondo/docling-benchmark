"""品質判定（U-13）、整合性検査（U-14）、ハイブリッド（U-15）。"""

import copy

import pytest
from PIL import Image, ImageDraw

from docling_benchmark.config import DEFAULTS
from docling_benchmark.pipelines import hybrid
from docling_benchmark.pipelines.base import PageOutput

SETTINGS = DEFAULTS["hybrid"]
TEXT = "これは品質判定を通る長さの本文です。数値は56,400円。"  # 20文字以上
NORMAL = {"mean_score": 0.9, "parse_score": 1.0}


def element(text=TEXT, kind="text", box=(0.1, 0.1, 0.9, 0.2), table=None):
    return {"type": kind, "text": text, "bbox": list(box) if box else None, "table": table}


def table(*cells, rows=2, cols=2):
    keys = ("row", "col", "row_span", "col_span", "text")
    return {"num_rows": rows, "num_cols": cols, "cells": [dict(zip(keys, c, strict=True)) for c in cells]}


def fired(*elements, confidence=NORMAL, ink=0.05, status="ok", enable=(), disable=()):
    settings = copy.deepcopy(SETTINGS)
    for name in enable:
        settings["rules"][name]["enabled"] = True
    for name in disable:
        settings["rules"][name]["enabled"] = False
    values = hybrid.signals({"elements": list(elements)}, confidence, ink)
    return hybrid.fired_rules(values, status, settings)


def test_normal_page_fires_nothing():
    assert fired(element()) == []


@pytest.mark.parametrize(
    ("status", "expected"), [("ok", []), ("partial", ["b_failed"]), ("failed", ["b_failed"])]
)
def test_b_failed(status, expected):
    assert fired(element(), status=status) == expected


@pytest.mark.parametrize(
    ("text", "ink", "expected"),
    [
        ("あ" * 19, 0.01, ["sparse_text"]),
        ("あ " * 19, 0.01, ["sparse_text"]),  # 空白は数えない
        ("あ" * 20, 0.01, []),
        ("あ" * 19, 0.0099, []),
    ],
)
def test_sparse_text(text, ink, expected):
    assert fired(element(text), ink=ink) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a" * 98 + "\ufffd\ue000", []),  # ちょうど 2%
        ("a" * 97 + "\ufffd\ue000\x07", ["garbled_text"]),
        ("a" * 49 + "(cid:3)", []),  # (cid:N) は分子と分母で1文字
        ("a" * 48 + "(cid:12)", ["garbled_text"]),
        ("a" * 30 + "\n\t", []),
    ],
)
def test_garbled_text(text, expected):
    assert fired(element(text)) == expected


def test_table_cells_count_as_characters():
    cells = [(0, 0, 1, 1, "品番"), (0, 1, 1, 1, "品名" * 10), (1, 0, 1, 1, "AX"), (1, 1, 1, 1, "センサ")]
    assert fired(element("", "table", table=table(*cells))) == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (table((0, 0, 1, 1, "x" * 30), (0, 1, 1, 1, "y"), (1, 0, 1, 1, ""), (1, 1, 1, 1, "")), []),  # 50%
        (table((0, 0, 1, 1, "x" * 30), (0, 1, 1, 1, ""), (1, 0, 1, 1, ""), (1, 1, 1, 1, "")), ["table_inconsistent"]),
        (table((0, 0, 1, 2, "x" * 30), (0, 1, 1, 1, "y")), ["table_inconsistent"]),  # 重なり
        (table((0, 0, 1, 3, "x" * 30)), ["table_inconsistent"]),  # 格子の外
        (table(), ["table_inconsistent"]),
    ],
)
def test_table_inconsistent(value, expected):
    assert fired(element(), element("", "table", box=(0.1, 0.5, 0.9, 0.9), table=value)) == expected


@pytest.mark.parametrize(
    ("box", "expected"),
    [
        ((0.0, 0.0, 0.4, 0.4), []),  # IoU 0.5 は超えていない
        ((0.0, 0.0, 0.4, 0.39), ["overlap"]),
        (None, []),
    ],
)
def test_overlap(box, expected):
    assert fired(element(box=(0.0, 0.0, 0.4, 0.2)), element(box=box)) == expected


def test_small_element_inside_a_large_table_does_not_overlap():
    cells = [(0, 0, 1, 1, "x"), (0, 1, 1, 1, "y"), (1, 0, 1, 1, "z"), (1, 1, 1, 1, "w")]
    big = element("", "table", box=(0.0, 0.0, 0.9, 0.9), table=table(*cells))
    assert fired(element(box=(0.1, 0.1, 0.5, 0.14)), big) == []


@pytest.mark.parametrize(
    ("confidence", "expected"),
    [
        ({"mean_score": 0.79, "parse_score": 1.0}, ["low_confidence"]),
        ({"mean_score": 0.8, "parse_score": 1.0}, []),
        ({"mean_score": None, "parse_score": 1.0}, []),
        ({"mean_score": float("nan"), "parse_score": 1.0}, []),
        ({"parse_score": 1.0}, []),
        (None, []),
    ],
)
def test_low_confidence(confidence, expected):
    assert fired(element(), confidence=confidence) == expected


def test_no_text_layer_is_off_by_default_and_uses_parse_score():
    scanned = {"mean_score": 0.9, "parse_score": None}
    assert fired(element(), confidence=scanned) == []
    assert fired(element(), confidence=scanned, enable=("no_text_layer",)) == ["no_text_layer"]
    assert fired(element(), enable=("no_text_layer",)) == []
    assert fired(element(), confidence=None, enable=("no_text_layer",)) == []


def test_disabled_rules_do_not_fire():
    assert fired(element("短い"), disable=("sparse_text",)) == []


def test_blank_page_fires_nothing():
    low = {"mean_score": 0.0, "parse_score": None}
    assert fired(confidence=low, ink=0.0004) == []
    assert fired(confidence=low, ink=0.0005) == ["low_confidence"]
    assert fired(confidence=low, ink=0.0004, status="failed") == ["b_failed", "low_confidence"]


def test_ink_ratio_counts_dark_pixels():
    image = Image.new("RGB", (10, 10), (255, 255, 255))
    ImageDraw.Draw(image).rectangle([0, 0, 9, 0], fill=(199, 199, 199))
    ImageDraw.Draw(image).rectangle([0, 1, 9, 1], fill=(200, 200, 200))
    assert hybrid.ink_ratio(image) == pytest.approx(0.1)


def a_result(text=TEXT, status="ok", closed=True):
    return PageOutput(status, common={"elements": [element(text)]}, info={"doclang_closed": closed})


def accepted(a, b_text, b_status="ok"):
    b_common = {"elements": [element(b_text)]}
    return hybrid.accept(a, a.common, b_common, b_status, SETTINGS)


def test_accepts_a_good_reanalysis():
    assert accepted(a_result(), TEXT) == (True, [])


@pytest.mark.parametrize(
    ("a", "b_text", "word"),
    [
        (a_result(status="partial", closed=False), TEXT, "打ち切り"),
        (a_result("あ" * 49), "b" * 100, "少ない"),
        (a_result("読めた本文。" + "あい" * 60), TEXT, "反復"),
        (a_result("x" * 100), TEXT, "反復"),
        (a_result("あいうえおかきくけこ" * 10), TEXT, "反復"),
        (a_result("a" * 40 + "\ufffd"), TEXT, "異常文字"),
    ],
)
def test_rejects_a_bad_reanalysis(a, b_text, word):
    ok, reasons = accepted(a, b_text)
    assert not ok and any(word in reason for reason in reasons), reasons


@pytest.mark.parametrize(
    "text",
    [
        "あ" * 50,  # B の 50% 以上
        "x" * 99,  # 100文字に届かない反復
        "あいうえおかきくけこ" * 9 + "さ" * 10,  # 9回まで
        "x" * 120 + "本文で終わる。",  # 末尾でない反復
    ],
)
def test_accepts_borderline_reanalysis(text):
    assert accepted(a_result(text), "b" * 100 if text == "あ" * 50 else TEXT) == (True, [])


def test_b_garbage_and_b_failure_do_not_block_a():
    assert accepted(a_result("読めた本文" * 4), "(cid:1)" * 200) == (True, [])
    assert accepted(a_result("短い"), "b" * 100, b_status="failed") == (True, [])


class Fake:
    def __init__(self, output=None, error=None, load_error=None):
        self.output, self.error, self.load_error = output, error, load_error
        self.calls = []

    def load(self):
        if self.load_error:
            raise self.load_error

    def warmup(self, path, page_no):
        self.calls.append("warmup")

    def convert_page(self, path, page_no):
        self.calls.append(page_no)
        if self.error:
            raise self.error
        return self.output

    def describe(self):
        return {"calls": "fake"}


def b_result(status="ok", text=TEXT):
    common = {"schema_version": 1, "method": "docling", "elements": [element(text) | {"source": "docling"}]}
    return PageOutput(status, common=common, raw={"b": 1}, info={"confidence": NORMAL, "conversion": "success"})


@pytest.fixture
def page(tmp_path):
    image = Image.new("RGB", (200, 200), (255, 255, 255))
    ImageDraw.Draw(image).rectangle([20, 20, 120, 60], fill=(0, 0, 0))
    image.save(tmp_path / "scan.png")
    return tmp_path / "scan.png"


def run(page, b, a, settings=SETTINGS):
    method = hybrid.Hybrid({"hybrid": settings}, docling=b, granite=a)
    return method.convert_page(page, 1)


def test_clean_page_keeps_b_without_calling_a(page):
    a = Fake(a_result())
    output = run(page, Fake(b_result()), a)
    info = output.info["hybrid"]
    assert a.calls == [] and output.status == "ok"
    assert (info["a_called"], info["a_succeeded"], info["adopted"], info["rules"]) == (False, False, "docling", [])
    assert output.common["method"] == "hybrid" and output.common["source"] == "docling"
    assert [e["source"] for e in output.common["elements"]] == ["docling"]
    assert output.common["doc_id"] == "scan" and output.raw == {"docling": {"b": 1}, "granite_v2": None}


def test_problem_page_uses_a(page):
    a = a_result("再解析した本文は十分な長さがあります。")
    a.raw = "<doclang></doclang>"
    output = run(page, Fake(b_result("partial")), Fake(a))
    info = output.info["hybrid"]
    assert (info["a_called"], info["a_succeeded"], info["adopted"]) == (True, True, "granite_v2")
    assert output.status == "ok" and info["rules"] == ["b_failed"]
    assert output.common["source"] == "granite_v2"
    assert [e["source"] for e in output.common["elements"]] == ["granite_v2"]
    assert output.raw["granite_v2"] == "<doclang></doclang>"
    assert set(info["times"]) == {"b_s", "judge_s", "a_s", "merge_s"} and min(info["times"].values()) >= 0


def test_rejected_a_keeps_b_with_reasons(page):
    output = run(page, Fake(b_result("partial")), Fake(a_result(status="partial", closed=False)))
    info = output.info["hybrid"]
    assert (info["a_called"], info["a_succeeded"], info["adopted"]) == (True, True, "docling")
    assert output.status == "partial" and info["rejections"]
    assert any("A の再解析を採用しない" in w for w in output.warnings)


@pytest.mark.parametrize(
    "a",
    [Fake(error=MemoryError("oom")), Fake(PageOutput("failed", errors=["CUDA out of memory"]))],
)
def test_a_failure_keeps_b_and_frees_the_cache(page, a, monkeypatch):
    freed = []
    monkeypatch.setattr(hybrid, "empty_cache", lambda: freed.append(True))
    output = run(page, Fake(b_result("partial")), a)
    info = output.info["hybrid"]
    assert (info["a_succeeded"], info["adopted"], output.status) == (False, "docling", "partial")
    assert info["a_errors"] and freed == [True]


def test_b_failure_calls_a_and_fails_only_when_both_are_unusable(page):
    output = run(page, Fake(error=RuntimeError("boom")), Fake(a_result()))
    assert (output.status, output.info["hybrid"]["adopted"]) == ("ok", "granite_v2")
    output = run(page, Fake(error=RuntimeError("boom")), Fake(error=RuntimeError("bang")))
    assert output.status == "failed" and output.common is None
    assert any("boom" in e for e in output.errors) and any("bang" in e for e in output.errors)


def test_load_failure_of_a_fails_hybrid_and_warmup_runs_both(page):
    method = hybrid.Hybrid({"hybrid": SETTINGS}, docling=Fake(), granite=Fake(load_error=OSError("no weights")))
    with pytest.raises(OSError):
        method.load()
    b, a = Fake(), Fake()
    method = hybrid.Hybrid({"hybrid": SETTINGS}, docling=b, granite=a)
    method.warmup(page, 1)
    assert b.calls == ["warmup"] and a.calls == ["warmup"]
    assert set(method.describe()) == {"docling", "granite_v2", "rules"}
