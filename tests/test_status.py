"""状態の変換（U-24）。"""

import pytest
from docling_core.types.doc import ContentLayer, DocItemLabel, DoclingDocument

from docling_benchmark.pipelines.base import count_elements, decide_status
from docling_benchmark.pipelines.granite_v2 import doclang_closed, judge

CLOSED = '<doclang version="1"><text>x</text></doclang>'
OPEN = '<doclang version="1"><text>x</text>'


@pytest.mark.parametrize(
    ("conversion", "n_elements", "expected"),
    [
        ("success", 0, "ok"),  # 白紙
        ("partial_success", 1, "partial"),
        ("partial_success", 0, "failed"),
        ("failure", 5, "failed"),
        ("skipped", 0, "failed"),
    ],
)
def test_decide_status(conversion, n_elements, expected):
    assert decide_status(conversion, n_elements) == expected


@pytest.mark.parametrize(
    ("raw", "closed"),
    [
        (CLOSED, True),
        ("前置き " + CLOSED + " 後ろ", True),
        (OPEN, False),
        ("</doclang>" + OPEN, False),
        ("<doclang/>", False),
        ("", False),
    ],
)
def test_doclang_closed_follows_the_parser(raw, closed):
    assert doclang_closed(raw) is closed


@pytest.mark.parametrize(("n_elements", "expected"), [(2, "partial"), (0, "failed")])
def test_unclosed_output_is_partial_even_when_the_conversion_succeeded(n_elements, expected):
    status, warnings = judge("success", OPEN, n_elements, "length", elapsed_s=1.0, limit_s=900)
    assert status == expected
    assert warnings == ["打ち切り: DocLang が閉じていない（停止理由: length）"]


def test_unspecified_stop_after_the_time_limit_is_a_suspected_timeout():
    status, warnings = judge("success", OPEN, 1, "unspecified", elapsed_s=901.0, limit_s=900)
    assert status == "partial"
    assert warnings == ["打ち切り疑い（timeout）"]


def test_closed_output_stays_ok_after_the_time_limit():
    assert judge("success", CLOSED, 0, "unspecified", elapsed_s=999.0, limit_s=900) == ("ok", [])


def test_conversion_failure_is_failed_even_with_closed_output():
    assert judge("failure", CLOSED, 3, "end_of_sequence", elapsed_s=1.0, limit_s=900)[0] == "failed"


def test_elements_are_counted_in_body_and_furniture():
    document = DoclingDocument(name="x")
    assert count_elements(document) == 0
    document.add_text(label=DocItemLabel.PAGE_HEADER, text="社外秘", content_layer=ContentLayer.FURNITURE)
    assert count_elements(document) == 1


def test_a_failed_conversion_without_output_is_not_called_truncated():
    assert judge("failure", "", 0, "unspecified", elapsed_s=1.0, limit_s=900) == ("failed", [])
    assert judge("failure", OPEN, 0, "length", elapsed_s=1.0, limit_s=900)[1]  # 途中までの出力があれば、知らせる
