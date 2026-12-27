"""保存済みの run の集計（eval/*.csv）から、表とグラフの報告（report/report.html）を作る。

実測でない値は「未計測」と書く。文書から来た文字（ファイル名、種類、エラー）は HTML エスケープする。
"""

import csv
import json
from html import escape
from pathlib import Path

NOT_MEASURED = "未計測"
# 方式の名前と色。色は方式に固定する（dataviz の参照パレットの1〜3番目）。
METHODS = {
    "granite_v2": ("A: Granite Docling V2", "#257de0"),
    "docling": ("B: Docling 標準", "#f47230"),
    "hybrid": ("C: ハイブリッド", "#00b894"),
}
_GROUPS = {
    "件数": [
        ("n_pages", "ページ"), ("ok", "成功"), ("partial", "一部成功"), ("failed", "失敗"),
        ("unsupported", "未対応"), ("unrun", "未実行"), ("evaluated", "評価"), ("success_rate", "成功率"),
    ],
    "本文": [
        ("cer_mean", "CER 平均"), ("cer_median", "CER 中央値"), ("wer_mean", "WER 平均"),
        ("omission_rate", "欠落率"), ("hallucination_rate", "誤生成率"),
    ],
    "数値と項目": [
        ("number_precision", "数値の適合率"), ("number_recall", "数値の再現率"), ("number_f1", "数値 F1"),
        ("value_recall", "項目値の再現率"), ("pair_recall", "項目と値の組の再現率"),
    ],
    "表・レイアウト・読み順": [
        ("table_precision", "表の適合率"), ("table_recall", "表の再現率"), ("table_teds", "TEDS"),
        ("table_cell_f1", "セル F1"), ("layout_detection_f1", "検出 F1"), ("layout_classification_f1", "分類 F1"),
        ("layout_mean_iou", "平均 IoU"), ("reading_order", "読み順"),
    ],
    "性能": [
        ("load_s", "読込（秒）"), ("seconds_median", "秒/ページ（中央値）"), ("seconds_mean", "秒/ページ（平均）"),
        ("pages_per_second", "ページ/秒"), ("vram_peak_mb", "VRAM ピーク（MB）"), ("ram_peak_mb", "RAM ピーク（MB）"),
    ],
    "C の再解析": [
        ("a_called", "A の呼び出し"), ("a_succeeded", "A の成功"), ("a_adopted", "A の採用"),
        ("reanalysis_rate", "再解析率"), ("adoption_rate", "採用率"),
    ],
}
_LOWER_IS_BETTER = [("cer_mean", "CER"), ("wer_mean", "WER"), ("omission_rate", "欠落率"), ("hallucination_rate", "誤生成率")]
_HIGHER_IS_BETTER = [
    ("number_f1", "数値 F1"), ("pair_recall", "項目と値の組"), ("table_teds", "TEDS"),
    ("table_cell_f1", "セル F1"), ("layout_detection_f1", "検出 F1"), ("reading_order", "読み順"),
]
_NOTES = (
    "指標は、定義できたページの平均。失敗と未実行は 0 点にせず、件数に出す。",
    "CER と WER は読み順の誤りも含む。順序に依存しない欠落率・誤生成率と合わせて見る。",
    "RAM のピークは RSS で、後に処理したページほど高く出やすい。",
)
_STYLE = """<style>
body{font-family:sans-serif;margin:24px;background:#fff;color:#191919}
table{border-collapse:collapse;margin-bottom:12px} th,td{border:1px solid #ddd;padding:4px 8px;text-align:right}
th:first-child,td:first-child{text-align:left} .scroll{overflow-x:auto} pre{white-space:pre-wrap}
</style>"""


def _read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def load(run_dir) -> tuple[dict, list[dict], list[dict]]:
    """run.json、集計の行、ページの行。"""
    run_dir = Path(run_dir)
    info = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    return info, _read_csv(run_dir / "eval" / "summary.csv"), _read_csv(run_dir / "eval" / "pages.csv")


def _value(text: str) -> str:
    """CSV の指標の値。空は未計測、小数は3桁。"""
    if text == "":
        return NOT_MEASURED
    return f"{float(text):.3f}" if "." in text else escape(text)


def _name(method: str) -> str:
    return METHODS.get(method, (method,))[0]


def _table(header: list[str], rows: list[list[str]]) -> str:
    """rows の値は、エスケープ済みの HTML。"""
    head = "".join(f"<th>{escape(label)}</th>" for label in header)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    return f'<div class="scroll"><table><tr>{head}</tr>{body}</table></div>'


def _summary_tables(rows: list[dict], with_group: bool) -> str:
    keys = ["方式", "種類", "変種"] if with_group else ["方式"]
    parts = []
    for title, columns in _GROUPS.items():
        body = []
        for row in rows:
            key = [escape(_name(row["method"]))]
            if with_group:
                key += [escape(row["category"]), escape(row["variant"])]
            body.append(key + [_value(row[column]) for column, _ in columns])
        parts.append(f"<h3>{title}</h3>" + _table(keys + [label for _, label in columns], body))
    return "".join(parts)


def _failures(run_dir: Path, pages: list[dict]) -> str:
    rows = []
    for row in pages:
        if row["status"] == "ok":
            continue
        record = run_dir / "pages" / row["method"] / row["doc_id"] / f"p{int(row['page_no']):03d}_r1.json"
        data = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else {}
        reasons = " / ".join([*data.get("errors", []), *data.get("warnings", [])])
        if row["status"] == "failed" and data.get("status") in ("ok", "partial"):  # 評価が失敗に改めた。
            reasons = "成果物が欠けているか、内容が違います"
        cells = [_name(row["method"]), row["doc_id"], row["page_no"], row["status"], reasons]
        rows.append([escape(cell) for cell in cells])
    if not rows:
        return "<p>1回目の実行で、失敗・一部成功・未対応・未実行のページは無い。</p>"
    return _table(["方式", "文書", "ページ", "状態", "理由"], rows)


def tables_html(run_dir) -> str:
    """集計表と、成功でないページの一覧。"""
    _, summary, pages = load(run_dir)
    totals = [r for r in summary if r["pages"] == "all" and r["category"] == "all"]
    overall = [r for r in totals if r["variant"] == "all"]
    split = [r for r in totals if r["variant"] != "all"]
    common = [r for r in summary if r["pages"] == "common"]
    grouped = [r for r in summary if r["pages"] == "all" and r["category"] != "all"]
    return (
        "<h2>全体</h2>" + _summary_tables(overall, False)
        + "<h2>デジタルとスキャン</h2>" + _summary_tables(split, True)
        + "<h2>共通ページ（全方式が成功し、正解がある）</h2>" + _summary_tables(common, True)
        + "<h2>文書の種類と変種</h2>" + _summary_tables(grouped, True)
        + "<h2>成功でないページ（1回目の実行）</h2>" + _failures(Path(run_dir), pages)
    )


def _number(text: str) -> float | None:
    return float(text) if text else None


def _bars(go, title: str, rows: list[dict], metrics: list[tuple[str, str]]):
    """方式ごとの棒。全方式で値の無い指標は除いて、表題に未計測と書く。"""
    measured = [(key, label) for key, label in metrics if any(r[key] for r in rows)]
    missing = [label for key, label in metrics if (key, label) not in measured]
    figure = go.Figure(
        [
            go.Bar(
                name=_name(row["method"]),
                x=[label for _, label in measured],
                y=[_number(row[key]) for key, _ in measured],
                marker_color=METHODS.get(row["method"], ("", None))[1],
            )
            for row in rows
        ]
    )
    if missing:
        title += f"（{'、'.join(missing)}は{NOT_MEASURED}）"
    figure.update_layout(title=title, barmode="group", bargap=0.3, bargroupgap=0.1, showlegend=True)
    return figure


def _scatter(go, pages: list[dict]):
    figure = go.Figure()
    for method, (label, color) in METHODS.items():
        rows = [r for r in pages if r["method"] == method and r["seconds"] and r["cer"]]
        if rows:
            figure.add_scatter(
                name=label,
                mode="markers",
                marker={"color": color, "size": 9},
                x=[float(r["seconds"]) for r in rows],
                y=[float(r["cer"]) for r in rows],
                text=[escape(f"{r['doc_id']} p{r['page_no']}") for r in rows],
            )
    figure.update_layout(title="ページごとの時間と CER", xaxis_title="秒", yaxis_title="CER", showlegend=True)
    return figure


def figures(run_dir) -> list:
    """指標、時間、メモリ、精度と時間の散布図。"""
    import plotly.graph_objects as go

    _, summary, pages = load(run_dir)
    overall = [r for r in summary if r["pages"] == "all" and r["category"] == "all" and r["variant"] == "all"]
    result = [
        _bars(go, "誤り（低いほど良い）", overall, _LOWER_IS_BETTER),
        _bars(go, "一致（高いほど良い）", overall, _HIGHER_IS_BETTER),
        _bars(go, "1ページの時間の中央値（秒）", overall, [("seconds_median", "秒/ページ")]),
        _bars(go, "メモリのピーク（MB）", overall, [("vram_peak_mb", "VRAM"), ("ram_peak_mb", "RAM")]),
        _scatter(go, pages),
    ]
    for figure in result:
        legend = {"orientation": "h", "yanchor": "bottom", "y": 1.0}  # 下に置くと、軸の見出しと重なる。
        figure.update_layout(template="plotly_white", height=400, legend=legend)
    return result


def _header(info: dict) -> str:
    environment, git = info.get("environment") or {}, info.get("git") or {}
    rows = [
        ("run ID", info.get("run_id")),
        ("開始", info.get("created_at")),
        ("git commit", git.get("commit")),
        ("GPU", environment.get("gpu") or "なし"),
        ("Python", environment.get("python")),
    ]
    details = {"config": info.get("config"), "methods": info.get("methods"), "packages": environment.get("packages")}
    notes = "".join(f"<li>{note}</li>" for note in _NOTES)
    return (
        "<h1>文書解析の比較</h1>"
        + _table(["項目", "値"], [[label, escape(str(value))] for label, value in rows])
        + f"<ul>{notes}</ul><details><summary>条件とモデル</summary>"
        + f"<pre>{escape(json.dumps(details, ensure_ascii=False, indent=1))}</pre></details>"
    )


def write_report(run_dir) -> Path:
    """run の report/report.html を書いて、そのパスを返す。先に evaluate_run が必要。"""
    import plotly.io as pio

    run_dir = Path(run_dir)
    info, _, _ = load(run_dir)
    charts = [pio.to_html(f, full_html=False, include_plotlyjs=i == 0) for i, f in enumerate(figures(run_dir))]
    html = (
        '<!doctype html><html lang="ja"><head><meta charset="utf-8">'
        f'<meta name="color-scheme" content="light"><title>文書解析の比較</title>{_STYLE}</head><body>'
        f"{_header(info)}<h2>グラフ</h2>{''.join(charts)}{tables_html(run_dir)}</body></html>"
    )
    path = run_dir / "report" / "report.html"
    path.parent.mkdir(exist_ok=True)
    path.write_text(html, encoding="utf-8")
    return path
