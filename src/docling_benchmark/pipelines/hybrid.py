"""C: B（Docling）の結果を品質判定し、問題のあるページだけ A（Granite Docling V2）で再解析する。"""

import itertools
import logging
import math
import re
import time
import unicodedata
from pathlib import Path

from ..environment import empty_cache, synchronize
from ..evaluation.structure import iou
from ..evaluation.text import page_text
from ..inputs import doc_id_of, render_page
from .base import PageOutput, common_of
from .docling_standard import DoclingStandard
from .granite_v2 import GraniteV2

_log = logging.getLogger(__name__)

INK_DPI = 72
_CID = re.compile(r"\(cid:\d+\)")
_LABELS = {
    "b_failed": "B の失敗か一部成功",
    "sparse_text": "文字が少ない",
    "garbled_text": "異常文字",
    "table_inconsistent": "表の不整合",
    "overlap": "要素の重なり",
    "low_confidence": "信頼度が低い",
    "no_text_layer": "抽出テキストセルなし",
}


def ink_ratio(image) -> float:
    """暗い画素（グレー値が 200 未満）の割合。"""
    histogram = image.convert("L").histogram()
    return sum(histogram[:200]) / (image.width * image.height)


def _characters(elements: list[dict]) -> tuple[int, int]:
    """空白を除く文字数と、そのうちの異常文字の数。(cid:N) は1文字の異常文字と数える。"""
    texts = [e.get("text", "") for e in elements]
    texts += [c["text"] for e in elements if e.get("table") for c in e["table"]["cells"]]
    total = bad = 0
    for text in texts:
        chars = [ch for ch in _CID.sub("\ufffd", text) if not ch.isspace()]
        total += len(chars)
        # 私用領域は Co、制御文字は Cc（改行とタブは空白として除いてある）。
        bad += sum(ch == "\ufffd" or unicodedata.category(ch) in ("Co", "Cc") for ch in chars)
    return total, bad


def _table_check(table: dict) -> tuple[float | None, bool]:
    """(空セル率, セルが無いか、重なるか、格子の外に出る)。"""
    cells = table["cells"]
    if not cells:
        return None, True
    covered, broken = set(), False
    for cell in cells:
        for r in range(cell["row"], cell["row"] + cell["row_span"]):
            for c in range(cell["col"], cell["col"] + cell["col_span"]):
                broken |= (r, c) in covered or not (0 <= r < table["num_rows"] and 0 <= c < table["num_cols"])
                covered.add((r, c))
    return sum(not c["text"].strip() for c in cells) / len(cells), broken


def signals(common: dict, confidence: dict | None, ink: float) -> dict:
    """判定に使う値。定義できないものは None。"""
    elements = common.get("elements", [])
    total, bad = _characters(elements)
    checks = [_table_check(e["table"]) for e in elements if e.get("table")]
    boxes = [e["bbox"] for e in elements if e.get("bbox")]
    mean = (confidence or {}).get("mean_score")
    parse = (confidence or {}).get("parse_score")
    return {
        "n_elements": len(elements),
        "chars": total,
        "garbled_ratio": bad / total if total else 0.0,
        "ink_ratio": ink,
        "max_empty_cell_ratio": max((ratio for ratio, _ in checks if ratio is not None), default=None),
        "broken_table": any(broken for _, broken in checks),
        "max_iou": max((iou(a, b) for a, b in itertools.combinations(boxes, 2)), default=None),
        "mean_score": mean if mean is not None and math.isfinite(mean) else None,
        # B の parse_score は、文字層の無いページで NaN（null）になる。
        "has_text_layer": None if confidence is None else parse is not None and math.isfinite(parse),
    }


def fired_rules(values: dict, b_status: str, settings: dict) -> list[str]:
    """発火した規則の名前。白紙（B が成功で要素が無く、暗い画素もほぼ無い）は何も発火しない。"""
    if b_status == "ok" and not values["n_elements"] and values["ink_ratio"] < settings["blank"]["max_ink_ratio"]:
        return []
    rules = settings["rules"]
    sparse = rules["sparse_text"]
    empty_ratio = values["max_empty_cell_ratio"]
    conditions = {
        "b_failed": b_status in ("failed", "partial"),
        "sparse_text": values["chars"] < sparse["max_chars"] and values["ink_ratio"] >= sparse["min_ink_ratio"],
        "garbled_text": values["garbled_ratio"] > rules["garbled_text"]["max_ratio"],
        "table_inconsistent": values["broken_table"]
        or (empty_ratio is not None and empty_ratio > rules["table_inconsistent"]["max_empty_cell_ratio"]),
        "overlap": (values["max_iou"] or 0) > rules["overlap"]["max_iou"],
        "low_confidence": values["mean_score"] is not None
        and values["mean_score"] < rules["low_confidence"]["min_mean_score"],
        "no_text_layer": values["has_text_layer"] is False,
    }
    return [name for name, hit in conditions.items() if hit and rules[name]["enabled"]]


def _repeats(text: str, rule: dict) -> bool:
    """末尾が、max_unit 文字以下の同じ並びの繰り返し（min_repeats 回以上、合計 min_chars 以上）か。"""
    text = text.rstrip()
    for size in range(1, rule["max_unit"] + 1):
        unit, count = text[-size:], 1
        while len(unit) == size and text[-size * (count + 1) : -size * count] == unit:
            count += 1
        if count >= rule["min_repeats"] and count * size >= rule["min_chars"]:
            return True
    return False


def accept(a: PageOutput, a_common: dict, b_common: dict, b_status: str, settings: dict) -> tuple[bool, list[str]]:
    """A の結果を採用できるか。できない理由も返す。"""
    rules = settings["accept"]
    reasons = []
    if a.status != "ok":
        reasons.append(f"A の状態が {a.status}")
    if a.info.get("doclang_closed") is False:
        reasons.append("打ち切り（DocLang が閉じていない）")
    total, bad = _characters(a_common["elements"])
    if total and bad / total > rules["max_garbled_ratio"]:
        reasons.append(f"異常文字が {bad / total:.1%}")
    if _repeats(page_text(a_common["elements"]), rules["repeat"]):
        reasons.append("末尾が反復")
    if b_status != "failed":
        b_total, b_bad = _characters(b_common["elements"])
        if total < rules["min_char_ratio"] * (b_total - b_bad):
            reasons.append(f"A の文字数 {total} が、B の {b_total - b_bad} に対して少ない")
    return not reasons, reasons


def _convert(method, path: Path, page_no: int) -> PageOutput:
    try:
        return method.convert_page(path, page_no)
    except Exception as exc:
        _log.exception("%s p%d の変換に失敗しました", path.name, page_no)
        return PageOutput("failed", errors=[f"{type(exc).__name__}: {exc}"])


class Hybrid:
    name = "hybrid"

    def __init__(self, config: dict, docling=None, granite=None):
        self.settings = config["hybrid"]
        self.b = docling or DoclingStandard(config)
        self.a = granite or GraniteV2(config)

    def load(self) -> None:
        self.b.load()
        self.a.load()  # A を読めなければ、C の読込の失敗にする。

    def warmup(self, path: Path, page_no: int) -> None:
        self.b.warmup(path, page_no)
        self.a.warmup(path, page_no)

    def describe(self) -> dict:
        return {"docling": self.b.describe(), "granite_v2": self.a.describe(), "rules": self.settings}

    def convert_page(self, path: Path, page_no: int) -> PageOutput:
        doc_id, clock, times = doc_id_of(path), time.perf_counter, {}

        started = clock()
        b = _convert(self.b, path, page_no)
        synchronize()
        times["b_s"] = clock() - started

        started = clock()
        b_common = common_of(b, doc_id, page_no, "docling")
        ink = ink_ratio(render_page(path, page_no, INK_DPI))
        values = signals(b_common or {}, b.info.get("confidence"), ink)
        rules = fired_rules(values, b.status, self.settings)
        times["judge_s"] = clock() - started

        a = a_common = None
        rejections = []
        started = clock()
        if rules:
            a = _convert(self.a, path, page_no)
            synchronize()
            if a.status == "failed":
                empty_cache()  # OOM は失敗の状態で返るので、次のページの前に解放する。
            a_common = common_of(a, doc_id, page_no, "granite_v2")
            _, rejections = accept(a, a_common or {"elements": []}, b_common or {"elements": []}, b.status, self.settings)
        times["a_s"] = clock() - started

        started = clock()
        use_a = a is not None and not rejections
        source = "granite_v2" if use_a else "docling"
        adopted, common = (a, a_common) if use_a else (b, b_common)
        warnings = list(adopted.warnings)
        if rules and not use_a:
            warnings.append("A の再解析を採用しない: " + "、".join(rejections))
        errors = list(adopted.errors)
        if adopted.status == "failed" and a is not None:
            errors = [*b.errors, *a.errors]
        if common is not None:
            common = common | {
                "method": self.name,
                "source": source,
                "doc_id": doc_id,
                "page_no": page_no,
                "elements": [e | {"source": source} for e in common["elements"]],
                "warnings": warnings,
            }
        times["merge_s"] = clock() - started

        _log.info(
            "C: %s p%d 発火=%s 採用=%s", doc_id, page_no, [_LABELS[r] for r in rules] or "なし", source
        )
        return PageOutput(
            adopted.status,
            document=adopted.document,
            raw={"docling": b.raw, "granite_v2": a.raw if a else None},
            errors=errors,
            warnings=warnings,
            info={
                "conversion": adopted.info.get("conversion"),
                "confidence": b.info.get("confidence"),
                "hybrid": {
                    "a_called": a is not None,
                    "a_succeeded": a is not None and a.status != "failed",
                    "adopted": source,
                    "rules": rules,
                    "signals": values,
                    "rejections": rejections,
                    "a_errors": a.errors if a else [],
                    "times": times,
                },
            },
            common=common,
        )
