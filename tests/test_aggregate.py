"""集計（U-12）と正解の検査（U-25）。"""

import csv
import hashlib
import json

import pytest

from docling_benchmark import cli
from docling_benchmark.config import ConfigError
from docling_benchmark.evaluation.aggregate import RULES_VERSION, evaluate_run, load_ground_truth

TEXT = "合計は56,400円です"


def element(text=TEXT, kind="text", bbox=(0.1, 0.1, 0.5, 0.2), table=None):
    return {"type": kind, "text": text, "bbox": list(bbox) if bbox else None, "table": table}


def table(rows, cols, *cells):
    keys = ("row", "col", "row_span", "col_span", "text")
    return {"num_rows": rows, "num_cols": cols, "cells": [dict(zip(keys, cell, strict=True)) for cell in cells]}


def gt_doc(doc_id, pages, category="quotation", variant="digital"):
    return {
        "schema_version": 1,
        "doc_id": doc_id,
        "lang": "ja",
        "category": category,
        "variant": variant,
        "source": "test",
        "pages": [
            {"page_no": n, "elements": [element()], "fields": [{"key": "合計", "value": "56,400"}]} for n in pages
        ],
    }


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def make_run(tmp_path, inputs, methods, pages, repetitions=1):
    """pages は {(方式, 文書, ページ, 反復): 記録の上書き}。common があれば共通形式も書く。"""
    run = tmp_path / "run"
    write(
        run / "run.json",
        {
            "inputs": [{"doc_id": d, "pages": n, "supported": s} for d, n, s in inputs],
            "config": {"benchmark": {"methods": methods, "repetitions": repetitions}},
            "methods": {m: {"loads": [{"load_s": 10.0}]} for m in methods},
        },
    )
    for (method, doc, page, rep), spec in pages.items():
        spec = dict(spec)
        common = spec.pop("common", None)
        record = {
            "method": method,
            "doc_id": doc,
            "page_no": page,
            "repetition": rep,
            "attempts": 1,
            "seconds": 1.0,
            "ram_peak_mb": 100.0,
            "vram": {"allocated_mb": None, "reserved_mb": None},
            "info": {},
            "artifacts": {},
        }
        record |= spec
        if rep == 1 and record.get("status") in ("ok", "partial"):
            elements = [e | {"order": i} for i, e in enumerate(common or [element()])]
            stem = f"{method}/{doc}/p{page:03d}.json"
            write(run / "raw" / stem, "raw")
            write(run / "common" / stem, {"elements": elements})
            record["artifacts"] = {f"{kind}/{stem}": digest(run / kind / stem) for kind in ("raw", "common")}
        write(run / "pages" / method / doc / f"p{page:03d}_r{rep}.json", record)
    return run


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def row(summary, method, pages="all", category="all", variant="all"):
    (found,) = [
        r for r in summary if (r["method"], r["pages"], r["category"], r["variant"]) == (method, pages, category, variant)
    ]
    return found


def test_summary_counts_means_common_pages_and_performance(tmp_path):
    write(tmp_path / "gt" / "a.json", gt_doc("a", [1, 2, 3, 4]))
    spurious = element("", "table", (0.1, 0.5, 0.9, 0.9), table(1, 1, (0, 0, 1, 1, "")))
    ok = {"status": "ok", "common": [element()]}
    pages = {
        ("docling", "a", 1, 1): ok | {"ram_peak_mb": 500.0, "vram": {"allocated_mb": 200.0, "reserved_mb": 300.0}},
        ("docling", "a", 1, 2): {"status": "ok", "seconds": 3.0},
        ("docling", "a", 2, 1): {"status": "partial", "seconds": 5.0, "common": [element("合計は56,400円でし")]},
        ("docling", "a", 3, 1): {"status": "failed"},
        ("docling", "x", 1, 1): {"status": "unsupported"},
        ("granite_v2", "a", 1, 1): {"status": "ok", "common": [element(), spurious]},
        ("granite_v2", "a", 2, 1): ok,
        ("granite_v2", "a", 3, 1): ok,
        ("granite_v2", "a", 4, 1): {"status": "ok", "common": [element("まったく違う内容")]},
        ("granite_v2", "x", 1, 1): {"status": "unsupported"},
    }
    run = make_run(tmp_path, [("a", 4, True), ("x", 1, False)], ["docling", "granite_v2"], pages, repetitions=2)
    rows, summary = evaluate_run(run, tmp_path / "gt")

    docling = row(summary, "docling")
    counts = ("n_pages", "ok", "partial", "failed", "unsupported", "unrun", "evaluated")
    assert [docling[k] for k in counts] == [5, 1, 1, 1, 1, 1, 2]
    assert (docling["success_rate"], docling["ok_rate"]) == (0.4, 0.2)
    assert docling["cer_mean"] == pytest.approx(1 / 12 / 2)
    assert (docling["seconds_median"], docling["seconds_mean"]) == (3.5, 3.5)
    assert docling["pages_per_second"] == pytest.approx(2 / 7)
    assert (docling["load_s"], docling["vram_peak_mb"], docling["ram_peak_mb"]) == (10.0, 200.0, 500.0)

    granite = row(summary, "granite_v2")
    assert granite["cer_median"] == 0 and granite["cer_mean"] > 0
    assert granite["table_precision"] == 0.0 and granite["table_recall"] is None
    common = row(summary, "granite_v2", pages="common")
    assert (common["n_pages"], common["table_precision"]) == (2, 0.0)
    assert row(summary, "docling", pages="common")["n_pages"] == 2
    assert row(summary, "docling", category="quotation", variant="digital")["evaluated"] == 2

    with open(run / "eval" / "pages.csv", encoding="utf-8") as handle:
        written = {(r["method"], r["doc_id"], r["page_no"]): r for r in csv.DictReader(handle)}
    assert len(written) == len(rows) == 10
    assert written[("docling", "a", "4")]["status"] == "unrun" and written[("docling", "a", "4")]["cer"] == ""
    first = written[("docling", "a", "1")]
    assert first["rules_version"] == str(RULES_VERSION) and len(first["gt_sha256"]) == 64
    assert first["value_recall"] == "1.0"
    assert (run / "eval" / "summary.csv").is_file()


def test_hybrid_reanalysis_and_adoption_rates(tmp_path):
    def hybrid(a_called, a_succeeded, adopted):
        info = {"hybrid": {"a_called": a_called, "a_succeeded": a_succeeded, "adopted": adopted}}
        return {"status": "ok", "info": info, "common": [element()]}

    pages = {
        ("hybrid", "a", 1, 1): hybrid(True, True, "granite_v2"),
        ("hybrid", "a", 2, 1): hybrid(True, False, "docling"),
        ("hybrid", "a", 3, 1): hybrid(False, False, "docling"),
    }
    _, summary = evaluate_run(make_run(tmp_path, [("a", 3, True)], ["hybrid"], pages), None)
    found = row(summary, "hybrid")
    assert (found["a_called"], found["a_succeeded"], found["a_adopted"]) == (2, 1, 1)
    assert (found["reanalysis_rate"], found["adoption_rate"]) == (pytest.approx(2 / 3), 0.5)
    assert found["evaluated"] == 0 and found["cer_mean"] is None


def test_ground_truth_of_other_documents_is_skipped(tmp_path):
    write(tmp_path / "gt" / "a.json", gt_doc("a", [1, 2]))
    (tmp_path / "gt" / "other.json").write_text("{broken", encoding="utf-8")
    loaded = load_ground_truth(tmp_path / "gt", {"a": 2})
    assert list(loaded) == ["a"] and len(loaded["a"]["sha256"]) == 64
    assert load_ground_truth(None, {"a": 2}) == {}


def test_ground_truth_tables_are_filled_like_the_common_format(tmp_path):
    doc = gt_doc("a", [1])
    doc["pages"][0]["elements"] = [element("", "table", table=table(2, 2, (0, 0, 1, 2, "h"), (1, 0, 1, 1, "x")))]
    write(tmp_path / "gt" / "a.json", doc)
    loaded = load_ground_truth(tmp_path / "gt", {"a": 1})["a"]
    cells = loaded["pages"][1]["elements"][0]["table"]["cells"]
    assert {(c["row"], c["col"], c["text"]) for c in cells} == {(0, 0, "h"), (1, 0, "x"), (1, 1, "")}


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(schema_version=2),
        lambda d: d.update(doc_id="b"),
        lambda d: d["pages"][1].update(page_no=1),
        lambda d: d["pages"].pop(),
        lambda d: d["pages"].append({"page_no": 3, "elements": [], "fields": []}),
        lambda d: d["pages"][0]["elements"][0].update(type="paragraph"),
        lambda d: d["pages"][0]["elements"][0].update(type="table"),
        lambda d: d["pages"][0]["elements"][0].update(type="table", table=table(1, 2, (0, 1, 1, 2, "x"))),
        lambda d: d["pages"][0]["elements"][0].update(bbox=[0.1, 0.1, 1.2, 0.2]),
        lambda d: d["pages"][0]["elements"][0].update(bbox=[0.5, 0.1, 0.1, 0.2]),
        lambda d: d["pages"][0]["elements"][0].update(text=None),
        lambda d: d["pages"][0]["fields"][0].pop("value"),
        lambda d: d["pages"][0].update(page_no=1.0),
        lambda d: d["pages"][0].update(elements={}),
        lambda d: d["pages"][0].update(fields={}),
        lambda d: d["pages"][0]["elements"][0].update(
            type="table", table=table(1, 1, (0, 0, 1, 1, "x"), (0, 0, 1, 1, "y"))
        ),
        lambda d: d.update(variant="all"),  # 集計の合計と区別できなくなる
        lambda d: d.update(category="all"),
    ],
)
def test_invalid_ground_truth_is_an_error(tmp_path, change):
    doc = gt_doc("a", [1, 2])
    change(doc)
    write(tmp_path / "gt" / "a.json", doc)
    with pytest.raises(ConfigError, match="a.json"):
        load_ground_truth(tmp_path / "gt", {"a": 2})


def test_missing_folder_or_broken_file_is_an_error(tmp_path):
    with pytest.raises(ConfigError):
        load_ground_truth(tmp_path / "none", {"a": 1})
    (tmp_path / "gt").mkdir()
    (tmp_path / "gt" / "a.json").write_text("{", encoding="utf-8")
    with pytest.raises(ConfigError, match="a.json"):
        load_ground_truth(tmp_path / "gt", {"a": 1})


def test_cli_evaluate_writes_the_tables(tmp_path):
    write(tmp_path / "gt" / "a.json", gt_doc("a", [1]))
    pages = {("docling", "a", 1, 1): {"status": "ok", "common": [element()]}}
    run = make_run(tmp_path, [("a", 1, True)], ["docling"], pages)
    assert cli.main(["evaluate", "--run", str(run), "--ground-truth", str(tmp_path / "gt")]) == 0
    assert (run / "eval" / "summary.csv").is_file()
    assert cli.main(["evaluate", "--run", str(run), "--ground-truth", str(tmp_path / "missing")]) == 2


def test_a_page_time_is_the_median_of_its_repetitions(tmp_path):
    pages = {("docling", "a", 1, rep): {"status": "ok", "seconds": s} for rep, s in ((1, 1.0), (2, 1.0), (3, 100.0))}
    run = make_run(tmp_path, [("a", 1, True)], ["docling"], pages, repetitions=3)
    rows, _ = evaluate_run(run, None)
    assert rows[0]["seconds"] == 1.0


def test_a_changed_or_missing_output_counts_as_failed(tmp_path):
    write(tmp_path / "gt" / "a.json", gt_doc("a", [1, 2]))
    ok = {"status": "ok", "common": [element()]}
    run = make_run(tmp_path, [("a", 2, True)], ["docling"], {("docling", "a", 1, 1): ok, ("docling", "a", 2, 1): ok})
    write(run / "common" / "docling" / "a" / "p002.json", {"elements": []})  # 記録の後で書き換わった
    rows, summary = evaluate_run(run, tmp_path / "gt")
    assert [r["status"] for r in rows] == ["ok", "failed"]
    assert rows[1]["evaluated"] is False and rows[1]["seconds"] is None
    assert row(summary, "docling")["failed"] == 1


def test_outputs_outside_the_run_are_not_trusted(tmp_path):
    ok = {"status": "ok", "common": [element()]}
    run = make_run(tmp_path, [("a", 1, True)], ["docling"], {("docling", "a", 1, 1): ok})
    (tmp_path / "outside").write_text("x")
    path = run / "pages" / "docling" / "a" / "p001_r1.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["artifacts"]["../outside"] = digest(tmp_path / "outside")
    write(path, record)
    rows, _ = evaluate_run(run, None)
    assert rows[0]["status"] == "failed"


def test_totals_are_also_split_into_digital_and_scanned(tmp_path):
    write(tmp_path / "gt" / "a.json", gt_doc("a", [1]))
    write(tmp_path / "gt" / "b.json", gt_doc("b", [1], category="invoice", variant="scan"))
    ok = {"status": "ok", "common": [element()]}
    pages = {("docling", "a", 1, 1): ok, ("docling", "b", 1, 1): ok}
    run = make_run(tmp_path, [("a", 1, True), ("b", 1, True)], ["docling"], pages)
    _, summary = evaluate_run(run, tmp_path / "gt")
    assert [row(summary, "docling", variant=v)["n_pages"] for v in ("digital", "scan")] == [1, 1]


def test_artifacts_of_another_page_are_not_trusted(tmp_path):
    ok = {"status": "ok", "common": [element()]}
    run = make_run(tmp_path, [("a", 2, True)], ["docling"], {("docling", "a", 1, 1): ok, ("docling", "a", 2, 1): ok})
    pages = run / "pages" / "docling" / "a"
    record = json.loads((pages / "p002_r1.json").read_text(encoding="utf-8"))
    record["artifacts"] = json.loads((pages / "p001_r1.json").read_text(encoding="utf-8"))["artifacts"]
    write(pages / "p002_r1.json", record)
    write(run / "common" / "docling" / "a" / "p002.json", {"elements": []})
    rows, _ = evaluate_run(run, None)
    assert [r["status"] for r in rows] == ["ok", "failed"]


def test_an_output_linked_from_outside_the_run_is_not_trusted(tmp_path):
    run = make_run(tmp_path, [("a", 1, True)], ["docling"], {("docling", "a", 1, 1): {"status": "ok"}})
    common, outside = run / "common" / "docling" / "a" / "p001.json", tmp_path / "outside.json"
    outside.write_bytes(common.read_bytes())
    common.unlink()
    common.symlink_to(outside)
    rows, _ = evaluate_run(run, None)
    assert rows[0]["status"] == "failed"


def test_pages_without_ground_truth_have_no_digital_or_scan_total(tmp_path):
    run = make_run(tmp_path, [("a", 1, True)], ["docling"], {("docling", "a", 1, 1): {"status": "ok"}})
    _, summary = evaluate_run(run, None)
    assert {r["variant"] for r in summary if r["pages"] == "all" and r["category"] == "all"} == {"all"}


def test_an_unreadable_output_counts_as_failed(tmp_path):
    write(tmp_path / "gt" / "a.json", gt_doc("a", [1]))
    run = make_run(tmp_path, [("a", 1, True)], ["docling"], {("docling", "a", 1, 1): {"status": "ok"}})
    common, path = run / "common" / "docling" / "a" / "p001.json", run / "pages" / "docling" / "a" / "p001_r1.json"
    common.write_text("{", encoding="utf-8")
    record = json.loads(path.read_text(encoding="utf-8"))
    record["artifacts"]["common/docling/a/p001.json"] = digest(common)  # ハッシュは合うが、読めない
    write(path, record)
    rows, _ = evaluate_run(run, tmp_path / "gt")
    assert rows[0]["status"] == "failed" and rows[0]["seconds"] is None


def test_common_pages_are_also_totalled_per_variant(tmp_path):
    write(tmp_path / "gt" / "a.json", gt_doc("a", [1]))
    write(tmp_path / "gt" / "b.json", gt_doc("b", [1, 2], variant="scan_strong"))
    ok = {"status": "ok", "common": [element()]}
    pages = {(m, d, p, 1): ok for m in ("docling", "granite_v2") for d, p in (("a", 1), ("b", 1), ("b", 2))}
    pages[("granite_v2", "b", 2, 1)] = {"status": "failed"}  # 失敗した方式があっても、同じページで比べる。
    run = make_run(tmp_path, [("a", 1, True), ("b", 2, True)], ["docling", "granite_v2"], pages)
    _, summary = evaluate_run(run, tmp_path / "gt")
    assert row(summary, "docling", variant="scan_strong")["n_pages"] == 2
    assert row(summary, "docling", pages="common", variant="scan_strong")["n_pages"] == 1
    assert row(summary, "docling", pages="common", variant="digital")["n_pages"] == 1
    assert row(summary, "docling", pages="common")["n_pages"] == 2


def test_ground_truth_labelled_unknown_is_totalled_apart_from_pages_without_it(tmp_path):
    write(tmp_path / "gt" / "a.json", gt_doc("a", [1], variant="unknown"))
    ok = {"status": "ok", "common": [element()]}
    pages = {("docling", "a", 1, 1): ok, ("docling", "b", 1, 1): ok}
    run = make_run(tmp_path, [("a", 1, True), ("b", 1, True)], ["docling"], pages)  # b は正解なし
    _, summary = evaluate_run(run, tmp_path / "gt")
    assert row(summary, "docling", variant="unknown")["n_pages"] == 1
    assert row(summary, "docling", pages="common", variant="unknown")["n_pages"] == 1
