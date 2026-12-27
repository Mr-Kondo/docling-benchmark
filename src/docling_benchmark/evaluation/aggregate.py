"""run の記録と共通形式から指標を計算し、集計する（規則の版 1）。"""

import csv
import hashlib
import json
import logging
import statistics
from pathlib import Path

from ..config import METHODS, ConfigError
from ..records import load_common
from . import structure, text

RULES_VERSION = 1
_log = logging.getLogger(__name__)

_SUCCESS = ("ok", "partial")
_STATUSES = (*_SUCCESS, "failed", "unsupported", "unrun")
# 共通形式の type（normalization が出す値と other）。
_TYPES = (
    "title", "section_header", "text", "list_item", "footnote", "caption",
    "table", "picture", "formula", "code", "page_header", "page_footer", "other",
)
METRICS = (
    "cer", "wer", "omission_rate", "hallucination_rate",
    "number_precision", "number_recall", "number_f1", "value_recall", "pair_recall",
    "table_precision", "table_recall", "table_teds", "table_cell_f1",
    "layout_detection_f1", "layout_classification_f1", "layout_mean_iou", "reading_order",
)
_WITH_MEDIAN = ("cer", "wer")  # 1 を超えることがあるので、平均と中央値を出す。


def load_ground_truth(gt_dir: Path | str | None, pages: dict[str, int]) -> dict[str, dict]:
    """入力の文書の正解を読んで検査する。pages は {doc_id: ページ数}。正解の無い文書は含めない。"""
    if gt_dir is None:
        return {}
    folder = Path(gt_dir)
    if not folder.is_dir():
        raise ConfigError(f"正解のフォルダがありません: {folder}")
    truth = {}
    for doc_id, n_pages in pages.items():
        path = folder / f"{doc_id}.json"
        if not path.is_file():
            continue
        raw = path.read_bytes()
        try:
            document = _checked_truth(json.loads(raw), doc_id, n_pages)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ConfigError(f"正解が不正です: {path.name}: {type(exc).__name__}: {exc}") from exc
        truth[doc_id] = document | {"sha256": hashlib.sha256(raw).hexdigest()}
    return truth


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _checked_truth(data: dict, doc_id: str, n_pages: int) -> dict:
    _require(data["schema_version"] == 1, "schema_version は 1")
    _require(data["doc_id"] == doc_id, f"doc_id がファイル名と違います: {data['doc_id']!r}")
    numbers = [page["page_no"] for page in data["pages"]]
    valid = all(type(n) is int for n in numbers) and sorted(numbers) == list(range(1, n_pages + 1))
    _require(valid, f"ページ番号が 1〜{n_pages} と一致しません: {numbers}")
    for page in data["pages"]:
        _require(isinstance(page["elements"], list) and isinstance(page["fields"], list), "elements と fields は配列")
        for element in page["elements"]:
            _check_element(element)
        for field in page["fields"]:
            _require(isinstance(field["key"], str) and isinstance(field["value"], str), f"項目は文字列: {field}")
    for key in ("category", "variant"):  # all は、集計の合計に使う。
        reserved = ("all", "unknown")  # 集計の合計と、正解の無いページの印に使う
        _require(isinstance(data[key], str) and data[key] not in reserved, f"{key} は {reserved} 以外の文字列: {data[key]!r}")
    by_number = {page["page_no"]: page for page in data["pages"]}
    return {"category": data["category"], "variant": data["variant"], "pages": by_number}


def _check_element(element: dict) -> None:
    _require(element["type"] in _TYPES, f"type が不正です: {element['type']!r}")
    _require(isinstance(element["text"], str), "text は文字列")
    box = element.get("bbox")
    if box is not None:
        x0, y0, x1, y1 = box
        _require(0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1, f"bbox が範囲外か順序違い: {box}")
    if element["type"] == "table":
        _require(isinstance(element.get("table"), dict), "type が table の要素には table が必要")
    if element.get("table") is not None:
        _fill_table(element["table"])


def _fill_table(table: dict) -> None:
    """セルが格子に収まることを確かめ、覆われない位置を空の 1x1 で埋める（共通形式と同じ）。"""
    rows, cols = table["num_rows"], table["num_cols"]
    _require(rows >= 1 and cols >= 1, "表の行数と列数は 1 以上")
    covered = set()
    for cell in table["cells"]:
        r, c, rs, cs = cell["row"], cell["col"], cell["row_span"], cell["col_span"]
        inside = 0 <= r and 0 <= c and 1 <= rs and 1 <= cs and r + rs <= rows and c + cs <= cols
        _require(inside and isinstance(cell["text"], str), f"セルが不正か、格子に収まりません: {cell}")
        span = {(i, j) for i in range(r, r + rs) for j in range(c, c + cs)}
        _require(not span & covered, f"セルが重なっています: {cell}")
        covered |= span
    table["cells"] += [
        {"row": i, "col": j, "row_span": 1, "col_span": 1, "text": ""}
        for i in range(rows)
        for j in range(cols)
        if (i, j) not in covered
    ]


def page_metrics(predicted: list[dict], truth_page: dict) -> dict:
    """1ページの指標。定義できないものは None。"""
    elements = truth_page["elements"]
    reference, hypothesis = text.page_text(elements), text.page_text(predicted)
    omission, hallucination = text.omission_and_hallucination(reference, hypothesis)
    numbers = text.numbers_prf(reference, hypothesis)
    tables = structure.table_scores(predicted, elements)
    layout = structure.layout_scores(predicted, elements)
    return {
        "cer": text.cer(reference, hypothesis),
        "wer": text.wer(reference, hypothesis),
        "omission_rate": omission,
        "hallucination_rate": hallucination,
        **{f"number_{name}": value for name, value in numbers.items()},
        **text.field_scores(truth_page["fields"], predicted),
        **{f"table_{name}": value for name, value in tables.items()},
        **{f"layout_{name}": value for name, value in layout.items()},
        "reading_order": structure.reading_order_score(predicted, elements),
    }


def evaluate_run(run_dir: Path, gt_dir: Path | str | None) -> tuple[list[dict], list[dict]]:
    """eval/pages.csv と eval/summary.csv を書き、(ページの行, 集計の行) を返す。"""
    run_dir = Path(run_dir)
    if not (run_dir / "run.json").is_file():
        raise ConfigError(f"run がありません: {run_dir}")
    info = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    documents = info["inputs"]
    truth = load_ground_truth(gt_dir, {d["doc_id"]: d["pages"] for d in documents if d["supported"]})
    # 再開で config の methods は入れ替わるので、実行した方式も含める。
    used = {*info["config"]["benchmark"]["methods"], *info["methods"]}
    methods = [m for m in METHODS if m in used or (run_dir / "pages" / m).is_dir()]
    repetitions = info["config"]["benchmark"]["repetitions"]
    rows = [
        _page_row(run_dir, method, doc, page_no, repetitions, truth.get(doc["doc_id"]))
        for method in methods
        for doc in documents
        for page_no in range(1, doc["pages"] + 1)
    ]
    summary = _summarize(rows, methods, info["methods"])
    _write_csv(run_dir / "eval" / "pages.csv", rows)
    _write_csv(run_dir / "eval" / "summary.csv", summary)
    return rows, summary


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _page_row(run_dir: Path, method: str, doc: dict, page_no: int, repetitions: int, truth: dict | None) -> dict:
    name = f"{method}/{doc['doc_id']}/p{page_no:03d}"
    records = [_read(run_dir / "pages" / f"{name}_r{rep}.json") for rep in range(1, repetitions + 1)]
    first = records[0] or {}
    common = None
    if first.get("status") in _SUCCESS and (common := load_common(run_dir, first, name)) is None:
        _log.warning("成果物が欠けているか、内容が違うか、読めないので失敗にします: %s", name)
        first = records[0] = first | {"status": "failed"}
    # 「running」のまま残った記録は中断なので、未実行に数える。
    status = first.get("status") if first.get("status") in _STATUSES else "unrun"
    records = [r for r in records if r]
    seconds = [r["seconds"] for r in records if r.get("status") in _SUCCESS and "seconds" in r]
    vram = [r.get("vram") or {} for r in records]
    metrics = {}
    if status in _SUCCESS and truth:
        metrics = page_metrics(common["elements"], truth["pages"][page_no])
    hybrid = (first.get("info") or {}).get("hybrid")
    return {
        "method": method,
        "doc_id": doc["doc_id"],
        "page_no": page_no,
        "category": truth["category"] if truth else "unknown",
        "variant": truth["variant"] if truth else "unknown",
        "status": status,
        "evaluated": bool(metrics),
        "seconds": _median(seconds),
        "ram_peak_mb": _peak(r.get("ram_peak_mb") for r in records),
        "vram_allocated_mb": _peak(v.get("allocated_mb") for v in vram),
        "vram_reserved_mb": _peak(v.get("reserved_mb") for v in vram),
        **{metric: metrics.get(metric) for metric in METRICS},
        "a_called": hybrid["a_called"] if hybrid else None,
        "a_succeeded": hybrid["a_succeeded"] if hybrid else None,
        "a_adopted": hybrid["adopted"] == "granite_v2" if hybrid else None,
        "rules_version": RULES_VERSION,
        "gt_sha256": truth["sha256"] if truth else None,
    }


def _peak(values) -> float | None:
    return max((v for v in values if v is not None), default=None)


def _mean(values: list) -> float | None:
    return statistics.fmean(values) if values else None


def _median(values: list) -> float | None:
    return statistics.median(values) if values else None


def _summarize(rows: list[dict], methods: list[str], loads: dict) -> list[dict]:
    """方式ごとの全体と、文書の種類×変種、全方式が成功した共通ページの集計。"""
    by_page = {}
    for row in rows:
        by_page.setdefault((row["doc_id"], row["page_no"]), []).append(row)
    common = {
        key for key, found in by_page.items() if all(r["status"] in _SUCCESS and r["gt_sha256"] for r in found)
    }
    groups = sorted({(r["category"], r["variant"]) for r in rows})
    summary = []
    for method in methods:
        own = [r for r in rows if r["method"] == method]
        times = [load["load_s"] for load in loads.get(method, {}).get("loads", [])]
        summary.append(_aggregate(method, "all", "all", "all", own, _median(times)))
        # デジタルとスキャンは、分けた合計も出す（正解の無いページは、種類が分からないので入れない）。
        variants = sorted({r["variant"] for r in own} - {"unknown"})
        for variant in variants:
            selected = [r for r in own if r["variant"] == variant]
            summary.append(_aggregate(method, "all", "all", variant, selected, _median(times)))
        for category, variant in groups:
            selected = [r for r in own if (r["category"], r["variant"]) == (category, variant)]
            summary.append(_aggregate(method, "all", category, variant, selected, _median(times)))
        shared = [r for r in own if (r["doc_id"], r["page_no"]) in common]
        for variant in ["all", *variants]:  # 失敗した方式があっても、変種ごとに同じページで比べられるようにする。
            selected = [r for r in shared if variant in ("all", r["variant"])]
            summary.append(_aggregate(method, "common", "all", variant, selected, _median(times)))
    return summary


def _aggregate(method: str, pages: str, category: str, variant: str, rows: list[dict], load_s) -> dict:
    """失敗や未実行のページは 0 点にせず、件数に出す。指標は定義できたページで平均する。"""
    n = len(rows)
    counts = {status: sum(r["status"] == status for r in rows) for status in _STATUSES}
    result = {
        "method": method,
        "pages": pages,
        "category": category,
        "variant": variant,
        "n_pages": n,
        **counts,
        "evaluated": sum(r["evaluated"] for r in rows),
        "success_rate": (counts["ok"] + counts["partial"]) / n if n else None,
        "ok_rate": counts["ok"] / n if n else None,
    }
    for metric in METRICS:
        values = [r[metric] for r in rows if r[metric] is not None]
        if metric in _WITH_MEDIAN:
            result |= {f"{metric}_mean": _mean(values), f"{metric}_median": _median(values)}
        else:
            result[metric] = _mean(values)
    seconds = [r["seconds"] for r in rows if r["seconds"] is not None]
    result |= {
        "load_s": load_s,
        "seconds_median": _median(seconds),
        "seconds_mean": _mean(seconds),
        "pages_per_second": len(seconds) / sum(seconds) if sum(seconds) else None,
        "vram_peak_mb": _peak(r["vram_allocated_mb"] for r in rows),
        "ram_peak_mb": _peak(r["ram_peak_mb"] for r in rows),
    }
    judged = [r for r in rows if r["a_called"] is not None]
    called, succeeded, adopted = (sum(r[k] for r in judged) for k in ("a_called", "a_succeeded", "a_adopted"))
    result |= {
        "a_called": called if judged else None,
        "a_succeeded": succeeded if judged else None,
        "a_adopted": adopted if judged else None,
        "reanalysis_rate": called / n if judged else None,
        "adoption_rate": adopted / called if judged and called else None,
    }
    return result


def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with open(temporary, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)
