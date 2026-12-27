"""文書のページごとに、原本と A・B・C の結果を並べて表示する。

文書から来た文字は、すべて HTML エスケープする。
"""

import base64
import difflib
import io
import json
from html import escape
from pathlib import Path

from PIL import Image

from ..evaluation.text import normalize, page_text
from ..records import load_common
from .overlay import draw_boxes
from .report import METHODS, NOT_MEASURED

_STYLE = """<style>
.db-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.db-grid>div{min-width:0;overflow-x:auto}
.db-grid img{width:100%} .db-grid table{border-collapse:collapse;font-size:12px} .db-grid td{padding:2px 4px}
.db-grid pre,.db-grid .diff{white-space:pre-wrap;word-break:break-all}
.db-grid del{background:#ffd6d6;color:#000}
.db-grid ins{background:#d6f5d6;color:#000;text-decoration:none}
</style>"""


def _read(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _image_html(image, elements: list[dict]) -> str:
    small = image.copy()
    small.thumbnail((700, 1000))
    buffer = io.BytesIO()
    draw_boxes(small, elements).save(buffer, format="JPEG", quality=85)  # 走査画像は PNG だと大きい。
    return f'<img alt="" src="data:image/jpeg;base64,{base64.b64encode(buffer.getvalue()).decode()}">'


def _table_html(table: dict) -> str:
    rows = [""] * table["num_rows"]
    for cell in sorted(table["cells"], key=lambda c: (c["row"], c["col"])):
        if 0 <= cell["row"] < len(rows):
            span = f'rowspan="{int(cell["row_span"])}" colspan="{int(cell["col_span"])}"'
            rows[cell["row"]] += f"<td {span}>{escape(cell['text'])}</td>"
    return f'<table border="1">{"".join(f"<tr>{row}</tr>" for row in rows)}</table>'


def _diff_html(reference: str, hypothesis: str) -> str:
    """正規化した本文の文字の差分。<del> は正解にだけ、<ins> は出力にだけある文字。"""
    a, b = normalize(reference), normalize(hypothesis)
    parts = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            parts.append(escape(a[i1:i2]))
            continue
        if i2 > i1:
            parts.append(f"<del>{escape(a[i1:i2])}</del>")
        if j2 > j1:
            parts.append(f"<ins>{escape(b[j1:j2])}</ins>")
    return f'<div class="diff">{"".join(parts)}</div>'


def _method_column(run_dir: Path, method: str, doc_id: str, page_no: int, image, truth_page: dict | None) -> str:
    name = f"{method}/{doc_id}/p{page_no:03d}"
    title = f"<h4>{escape(METHODS[method][0])}</h4>"
    record = _read(run_dir / "pages" / f"{name}_r1.json")
    if record is None:
        return title + "<p>未実行</p>"
    elements = []
    if record["status"] in ("ok", "partial"):  # 失敗したページの出力は読まない。
        common = load_common(run_dir, record, name)
        if common is None:
            return title + "<p>成果物が欠けているか、内容が違います（失敗として扱います）</p>"
        elements = common["elements"]
    seconds = record.get("seconds")
    time = NOT_MEASURED if seconds is None else f"{seconds:.1f} 秒"
    text = page_text(elements)
    parts = [title, f"<p>状態: {escape(record['status'])} / {time}</p>", _image_html(image, elements)]
    parts.append(f"<pre>{escape(text)}</pre>")
    parts += [_table_html(e["table"]) for e in elements if e.get("table")]
    if truth_page:
        parts.append("<h5>正解との差分</h5>" + _diff_html(page_text(truth_page["elements"]), text))
    hybrid = (record.get("info") or {}).get("hybrid")
    log = {"errors": record.get("errors"), "warnings": record.get("warnings")} | ({"hybrid": hybrid} if hybrid else {})
    log_text = escape(json.dumps(log, ensure_ascii=False, indent=1))
    parts.append(f"<details{' open' if hybrid else ''}><summary>判定ログ</summary><pre>{log_text}</pre></details>")
    return "".join(parts)


def page_html(run_dir, doc_id: str, page_no: int, gt_dir=None) -> str:
    """1ページの原本と3方式の結果を、4列の HTML にする。"""
    run_dir = Path(run_dir)
    image = Image.open(run_dir / "images" / doc_id / f"p{page_no:03d}.png")
    truth = _read(Path(gt_dir) / f"{doc_id}.json") if gt_dir else None
    truth_page = next((p for p in truth["pages"] if p["page_no"] == page_no), None) if truth else None
    original = "<h4>原本</h4>" + _image_html(image, [])
    if truth_page:
        original += f"<h5>正解</h5><pre>{escape(page_text(truth_page['elements']))}</pre>"
    else:
        original += "<p>正解なし</p>"
    columns = [original] + [_method_column(run_dir, m, doc_id, page_no, image, truth_page) for m in METHODS]
    body = "".join(f"<div>{column}</div>" for column in columns)
    return f'{_STYLE}<h3>{escape(doc_id)} p{page_no}</h3><div class="db-grid">{body}</div>'


def show(run_dir, gt_dir=None) -> None:
    """ページを選ぶ部品と、比較の表示を出す（Notebook 用）。"""
    import ipywidgets as widgets
    from IPython.display import HTML, display

    info = _read(Path(run_dir) / "run.json")
    pages = [
        (f"{d['doc_id']} p{n}", (d["doc_id"], n))
        for d in info["inputs"]
        if d["supported"]
        for n in range(1, d["pages"] + 1)
    ]
    choice = widgets.Dropdown(options=pages, description="ページ")
    output = widgets.Output()

    def render(_change=None):
        output.clear_output(wait=True)
        if choice.value:
            with output:
                display(HTML(page_html(run_dir, *choice.value, gt_dir)))

    choice.observe(render, names="value")
    display(choice, output)
    render()
