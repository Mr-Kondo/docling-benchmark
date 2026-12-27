"""表示の安全性（U-21）、枠の描画（U-22）、表示の依存境界（U-26）、報告。"""

import hashlib
import json
import subprocess
import sys

from PIL import Image

from docling_benchmark import cli
from docling_benchmark.evaluation.aggregate import evaluate_run
from docling_benchmark.visualization import overlay, report, viewer

DOC = "<script>x"  # ファイル名に使える文字で、HTML として解釈される文書 ID
TEXT = "<script>alert(1)</script> と & の本文"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def make_run(tmp_path):
    run = tmp_path / "run"
    table = {"num_rows": 1, "num_cols": 1, "cells": [{"row": 0, "col": 0, "row_span": 1, "col_span": 1, "text": TEXT}]}
    element = {"type": "text", "text": TEXT, "bbox": [0.1, 0.1, 0.5, 0.2], "table": None}
    elements = [element, {"type": "table", "text": "", "bbox": [0.1, 0.5, 0.9, 0.9], "table": table}]
    write(
        run / "run.json",
        {
            "run_id": "20261227-000000",
            "created_at": "2026-12-27T00:00:00+00:00",
            "inputs": [{"doc_id": DOC, "file": f"{DOC}.png", "pages": 1, "supported": True}],
            "config": {"benchmark": {"methods": ["docling"], "repetitions": 1, "ground_truth_dir": None}},
            "methods": {"docling": {"describe": {"device": "cpu"}, "loads": [{"load_s": 1.0}]}},
            "git": {"commit": "abc"},
            "environment": {"gpu": None, "python": "3.13", "packages": {}},
        },
    )
    record = {
        "status": "partial",
        "attempts": 1,
        "seconds": 1.0,
        "ram_peak_mb": 10.0,
        "vram": {"allocated_mb": None, "reserved_mb": None},
        "warnings": [TEXT],
        "errors": [],
        "info": {},
    }
    stem = f"docling/{DOC}/p001.json"
    write(run / "raw" / stem, "raw")
    write(run / "common" / stem, {"elements": elements})
    record["artifacts"] = {f"{k}/{stem}": hashlib.sha256((run / k / stem).read_bytes()).hexdigest() for k in ("raw", "common")}
    write(run / "pages" / "docling" / DOC / "p001_r1.json", record)
    (run / "images" / DOC).mkdir(parents=True)
    Image.new("RGB", (200, 300), (255, 255, 255)).save(run / "images" / DOC / "p001.png")
    truth = {
        "schema_version": 1,
        "doc_id": DOC,
        "lang": "ja",
        "category": "<i>zzcategory",
        "variant": "digital",
        "source": "test",
        "pages": [{"page_no": 1, "elements": [element | {"text": "<img src=x>"}], "fields": []}],
    }
    write(tmp_path / "gt" / f"{DOC}.json", truth)
    return run


def test_text_and_names_are_escaped(tmp_path):
    run = make_run(tmp_path)
    evaluate_run(run, tmp_path / "gt")
    page = viewer.page_html(run, DOC, 1, tmp_path / "gt")
    assert "&lt;script&gt;alert(1)" in page and "&lt;img src=x&gt;" in page
    assert "<script" not in page and "<img src=x>" not in page
    html = report.write_report(run).read_text(encoding="utf-8")
    assert "<script>x" not in html and "<script>alert" not in html
    assert "<i>zzcategory" not in html
    assert "未計測" in html  # CPU では VRAM を計測しない


def test_page_view_shows_status_text_table_and_diff(tmp_path):
    run = make_run(tmp_path)
    page = viewer.page_html(run, DOC, 1, tmp_path / "gt")
    assert "partial" in page and "data:image/jpeg;base64," in page
    assert "<td" in page and "diff" in page
    without_truth = viewer.page_html(run, DOC, 1, None)
    assert "正解なし" in without_truth


def test_viewer_shows_a_page_selector(tmp_path, capsys):
    viewer.show(make_run(tmp_path), None)  # IPython の外では、部品の表現を出すだけ
    assert "Dropdown" in capsys.readouterr().out


def test_boxes_are_drawn_without_resizing():
    image = Image.new("RGB", (100, 200), (255, 255, 255))
    elements = [{"type": "text", "bbox": [0.1, 0.1, 0.5, 0.5]}, {"type": "table", "bbox": None}]
    drawn = overlay.draw_boxes(image, elements)
    assert drawn.size == image.size and image.getpixel((10, 20)) == (255, 255, 255)
    assert drawn.getpixel((10, 20)) != (255, 255, 255)
    assert drawn.getpixel((30, 60)) == (255, 255, 255)  # 枠の中は塗らない


def test_visualization_imports_without_parsing_libraries():
    code = (
        "import sys\n"
        "for name in ('docling', 'docling_core', 'pypdfium2', 'rapidfuzz', 'apted'):\n"
        "    sys.modules[name] = None\n"
        "from docling_benchmark.visualization import overlay, report, viewer\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_a_changed_output_is_not_shown(tmp_path):
    run = make_run(tmp_path)
    element = {"type": "text", "text": "後から足した本文", "bbox": None, "table": None}
    write(run / "common" / "docling" / DOC / "p001.json", {"elements": [element]})
    page = viewer.page_html(run, DOC, 1)
    assert "後から足した本文" not in page and "成果物が欠けている" in page
    evaluate_run(run, None)
    assert "成果物が欠けている" in report.tables_html(run)  # 理由も示す


def test_overall_figures_have_one_bar_per_method(tmp_path):
    run = make_run(tmp_path)
    evaluate_run(run, tmp_path / "gt")
    assert len(report.figures(run)[0].data) == 1  # 変種ごとの合計は、全体の棒に混ぜない
    assert "デジタルとスキャン" in report.tables_html(run)


def test_cli_report_rebuilds_report_html(tmp_path):
    run = make_run(tmp_path)
    assert cli.main(["report", "--run", str(run)]) == 2  # 先に evaluate する
    evaluate_run(run, tmp_path / "gt")
    assert cli.main(["report", "--run", str(run)]) == 0
    assert (run / "report" / "report.html").is_file()


def test_a_broken_output_does_not_stop_the_page_view(tmp_path):
    run = make_run(tmp_path)
    common, path = run / "common" / "docling" / DOC / "p001.json", run / "pages" / "docling" / DOC / "p001_r1.json"
    common.write_text("{", encoding="utf-8")
    record = json.loads(path.read_text(encoding="utf-8"))
    record["artifacts"][f"common/docling/{DOC}/p001.json"] = hashlib.sha256(b"{").hexdigest()
    write(path, record)
    assert "成果物が欠けている" in viewer.page_html(run, DOC, 1)
    write(path, record | {"status": "failed", "artifacts": {}, "errors": ["上限に達した"]})
    assert "上限に達した" in viewer.page_html(run, DOC, 1)  # 失敗したページの出力は読まない


def test_common_page_totals_show_the_variant_and_failures_name_the_repetition(tmp_path):
    run = make_run(tmp_path)
    path = run / "pages" / "docling" / DOC / "p001_r1.json"
    write(path, json.loads(path.read_text(encoding="utf-8")) | {"status": "ok"})
    evaluate_run(run, tmp_path / "gt")
    html = report.tables_html(run)
    common = html.split("<h2>共通ページ")[1].split("<h2>")[0]
    assert "<th>変種</th>" in common and "<td>digital</td>" in common
    assert "1回目の実行で、失敗" in html
