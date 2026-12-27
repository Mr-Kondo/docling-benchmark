"""比較用の合成データ（PDF、画像だけのスキャン版、正解 JSON）を作る。

使い方: python scripts/make_dataset.py --out data --seed 1

同じ種なら同じファイルになる。字形は IPAex ゴシック（matplotlib-fontja 同梱、IPA フォントライセンス）。
内容の会社名と人名は架空。
"""

import argparse
import importlib.util
import json
import math
import random
import re
import time
from pathlib import Path

import numpy as np
import pypdfium2
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

WIDTH, HEIGHT = A4
FONT = "ipaexg"
SCAN_DPI = 150
LEVELS = {
    "weak": {"angle": 0.7, "blur": 0.0, "sigma": 12, "quality": 45},
    "medium": {"angle": 1.5, "blur": 0.8, "sigma": 25, "quality": 30},
    "strong": {"angle": 2.5, "blur": 1.2, "sigma": 40, "quality": 15},
}
_CELL_KEYS = ("row", "col", "row_span", "col_span", "text")
_NUMERIC = re.compile(r"[\d,.:%¥+-]+")


def font_path() -> Path:
    # matplotlib を読み込まずに、同梱フォントの場所だけを調べる。
    spec = importlib.util.find_spec("matplotlib_fontja")
    return next(Path(spec.origin).parent.rglob("ipaexg.ttf"))


def grid(rows: list[tuple]) -> list[tuple]:
    """結合の無いセル。"""
    return [(r, c, 1, 1, text) for r, row in enumerate(rows) for c, text in enumerate(row)]


def wrap(text: str, width: float, size: float, lang: str) -> list[str]:
    """日本語は文字で、英語は語で折り返す。行頭に句読点を置かない。"""
    units, joiner = (list(text), "") if lang == "ja" else (text.split(" "), " ")
    lines, line = [], ""
    for unit in units:
        candidate = line + joiner + unit if line else unit
        if line and unit not in "、。）」" and pdfmetrics.stringWidth(candidate, FONT, size) > width:
            lines.append(line)
            line = unit
        else:
            line = candidate
    return [*lines, line]


class Sheet:
    """1文書を描きながら、正解の要素を読み順に記録する。座標は左上原点のポイント。"""

    def __init__(self, path: Path, lang: str):
        self.canvas = canvas.Canvas(str(path), pagesize=A4, invariant=1)
        self.lang = lang
        self.pages = [{"page_no": 1, "elements": [], "fields": []}]

    def new_page(self) -> None:
        self.canvas.showPage()
        self.pages.append({"page_no": len(self.pages) + 1, "elements": [], "fields": []})

    def field(self, key: str, value: str) -> None:
        self.pages[-1]["fields"].append({"key": key, "value": value})

    def element(self, kind: str, text: str, box: tuple, table: dict | None = None) -> None:
        x0, y0, x1, y1 = box
        bbox = [round(v, 6) for v in (x0 / WIDTH, y0 / HEIGHT, x1 / WIDTH, y1 / HEIGHT)]
        self.pages[-1]["elements"].append({"type": kind, "text": text, "bbox": bbox, "table": table})

    def _draw(self, x: float, top: float, text: str, size: float) -> tuple:
        ascent, descent = pdfmetrics.getAscentDescent(FONT, size)
        self.canvas.setFont(FONT, size)
        self.canvas.drawString(x, HEIGHT - top - ascent, text)
        return x, top, x + pdfmetrics.stringWidth(text, FONT, size), top + ascent - descent

    def line(self, x: float, top: float, text: str, *, size: float = 10.5, kind: str = "text") -> float:
        box = self._draw(x, top, text, size)
        self.element(kind, text, box)
        return box[3]

    def centered(self, top: float, text: str, *, size: float, kind: str = "text") -> float:
        return self.line((WIDTH - pdfmetrics.stringWidth(text, FONT, size)) / 2, top, text, size=size, kind=kind)

    def paragraph(self, x: float, top: float, width: float, text: str, *, size: float = 10.5) -> float:
        boxes = [
            self._draw(x, top + i * size * 1.5, line, size)
            for i, line in enumerate(wrap(text, width, size, self.lang))
        ]
        box = (x, top, max(b[2] for b in boxes), boxes[-1][3])
        self.element("text", text, box)
        return box[3]

    def table(self, x, top, widths, cells, *, row_height=20, size=9.5, borders=True) -> float:
        """cells は (行, 列, 行の結合数, 列の結合数, 文字)。数字は右寄せにする。"""
        rows = max(r + rs for r, _, rs, _, _ in cells)
        ascent, descent = pdfmetrics.getAscentDescent(FONT, size)
        for r, c, rs, cs, text in cells:
            left, right = x + sum(widths[:c]), x + sum(widths[: c + cs])
            upper, lower = top + r * row_height, top + (r + rs) * row_height
            if borders:
                self.canvas.rect(left, HEIGHT - lower, right - left, lower - upper)
            if text:
                length = pdfmetrics.stringWidth(text, FONT, size)
                if length > right - left - 8:
                    raise ValueError(f"セルに収まりません: {text}")
                start = right - 4 - length if _NUMERIC.fullmatch(text) else left + 4
                self._draw(start, (upper + lower - (ascent - descent)) / 2, text, size)
        box = (x, top, x + sum(widths), top + rows * row_height)
        table = {"num_rows": rows, "num_cols": len(widths), "cells": [dict(zip(_CELL_KEYS, c, strict=True)) for c in cells]}
        self.element("table", "", box, table)
        return box[3]

    def image_table(self, x, top, widths, cells, *, row_height=22, size=10) -> float:
        """表を画像にして貼る（画像になった表）。"""
        scale = 3  # 貼る画像は 216 DPI
        rows = max(r + rs for r, _, rs, _, _ in cells)
        width, height = sum(widths), rows * row_height
        image = Image.new("L", (width * scale, height * scale), 255)
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype(str(font_path()), size * scale)
        for r, c, rs, cs, text in cells:
            left, right = sum(widths[:c]) * scale, sum(widths[: c + cs]) * scale
            upper, lower = r * row_height * scale, (r + rs) * row_height * scale
            draw.rectangle([left, upper, right - 1, lower - 1], outline=0, width=scale)
            draw.text((left + 4 * scale, (upper + lower) / 2), text, font=font, fill=0, anchor="lm")
        self.canvas.drawImage(ImageReader(image), x, HEIGHT - top - height, width=width, height=height)
        box = (x, top, x + width, top + height)
        table = {"num_rows": rows, "num_cols": len(widths), "cells": [dict(zip(_CELL_KEYS, c, strict=True)) for c in cells]}
        self.element("table", "", box, table)
        return box[3]

    def diagram(self, box: tuple, nodes: list[tuple], links: list[tuple]) -> None:
        """箱と矢印の図。nodes は (名前, 左, 上, 幅, 高さ)。図の中の文字は図の直後の要素にする。"""
        x0, y0, x1, y1 = box
        self.element("picture", "", box)
        self.canvas.rect(x0, HEIGHT - y1, x1 - x0, y1 - y0)
        for _, left, top, width, height in nodes:
            self.canvas.roundRect(left, HEIGHT - top - height, width, height, 6)
        for a, b in links:
            _, ax, ay, aw, ah = nodes[a]
            _, bx, by, bw, bh = nodes[b]
            forward = ax < bx
            start = (ax + aw if forward else ax, HEIGHT - ay - ah / 2)
            end = (bx if forward else bx + bw, HEIGHT - by - bh / 2)
            self.canvas.line(*start, *end)
            back = -6 if forward else 6
            self.canvas.line(*end, end[0] + back, end[1] + 4)
            self.canvas.line(*end, end[0] + back, end[1] - 4)
        for name, left, top, width, height in nodes:
            x = left + (width - pdfmetrics.stringWidth(name, FONT, 10)) / 2
            self.line(x, top + height / 2 - 6, name, size=10)


def quotation_ja(s: Sheet) -> None:
    s.line(400, 40, "発行日: 2026年6月10日", size=9)
    s.line(400, 56, "見積番号: Q-2026-0142", size=9)
    s.centered(85, "御見積書", size=20, kind="title")
    s.line(50, 130, "株式会社青葉製作所 御中", size=13)
    s.line(380, 150, "北星電子株式会社", size=11)
    s.line(380, 167, "札幌市中央区北一条西3丁目", size=9)
    s.line(380, 181, "TEL 011-000-0000", size=9)
    s.line(50, 215, "下記のとおりお見積り申し上げます。")
    s.line(50, 240, "御見積金額（税込） ¥146,300", size=13)
    cells = grid(
        [
            ("品番", "品名", "数量", "単価（円）", "金額（円）"),
            ("AX-100", "温度センサ", "12", "1,500", "18,000"),
            ("BX-205", "制御基板", "3", "12,800", "38,400"),
            ("CP-310", "電源ユニット", "2", "9,800", "19,600"),
            ("DK-420", "アルミ筐体", "5", "7,400", "37,000"),
            ("EM-055", "配線ハーネス", "10", "2,000", "20,000"),
        ]
    )
    cells += [
        (6, 0, 1, 4, "小計"), (6, 4, 1, 1, "133,000"),
        (7, 0, 1, 4, "消費税（10%）"), (7, 4, 1, 1, "13,300"),
        (8, 0, 1, 4, "合計"), (8, 4, 1, 1, "146,300"),
    ]
    y = s.table(50, 275, [70, 185, 50, 90, 100], cells)
    s.line(50, y + 20, "有効期限: 2026年7月31日")
    s.line(50, y + 40, "備考: 納期はご発注後3週間以内です。")
    s.line(50, 790, "北星電子株式会社 営業部", size=8, kind="page_footer")
    s.field("見積番号", "Q-2026-0142")
    s.field("合計", "146,300")
    s.field("有効期限", "2026年7月31日")


def spec_ja(s: Sheet) -> None:
    header = "文書番号 SP-2026-007 社外秘"
    s.line(380, 30, header, size=8, kind="page_header")
    s.line(50, 60, "温度計測ユニット TM-200 技術仕様書", size=17, kind="title")
    s.line(50, 105, "1. 概要", size=13, kind="section_header")
    y = s.paragraph(
        50, 128, 495,
        "本書は、温度計測ユニット TM-200 の機能と電気的仕様を定める。本ユニットは最大8点の温度センサを接続し、"
        "測定値を産業用ネットワークへ1秒周期で送信する。設定は上位機器から変更でき、電源を切っても保持される。",
    )
    s.line(50, y + 20, "2. 機能", size=13, kind="section_header")
    y += 45
    for item in (
        "・最大8チャンネルの測温抵抗体入力",
        "・Modbus RTU による上位通信",
        "・異常を検知したときの接点出力",
        "・設定値の不揮発保存",
    ):
        y = s.line(60, y, item, kind="list_item") + 6
    s.line(50, y + 14, "3. 電気的仕様", size=13, kind="section_header")
    cells = grid([("項目", "仕様", "備考")]) + [
        (1, 0, 1, 1, "定格電圧"), (1, 1, 1, 1, "DC 24V ±10%"), (1, 2, 2, 1, "逆接続保護あり"),
        (2, 0, 1, 1, "消費電流"), (2, 1, 1, 1, "120 mA 以下"),
        (3, 0, 1, 1, "測定範囲"), (3, 1, 1, 1, "-40〜150 ℃"), (3, 2, 1, 1, ""),
        (4, 0, 1, 1, "測定精度"), (4, 1, 1, 1, "±0.5 ℃"), (4, 2, 1, 1, "25 ℃ で校正"),
        (5, 0, 1, 1, "通信速度"), (5, 1, 1, 1, "19,200 bps"), (5, 2, 1, 1, ""),
        (6, 0, 1, 1, "保護等級"), (6, 1, 1, 1, "IP65"), (6, 2, 1, 1, ""),
    ]
    s.table(50, y + 40, [140, 200, 155], cells)
    s.line(285, 800, "1 / 2", size=8, kind="page_footer")
    s.field("定格電圧", "DC 24V")
    s.field("測定精度", "±0.5 ℃")
    s.field("通信速度", "19,200 bps")

    s.new_page()
    s.line(380, 30, header, size=8, kind="page_header")
    s.line(50, 70, "4. 環境条件", size=13, kind="section_header")
    y = s.paragraph(
        50, 93, 495,
        "周囲温度 -20〜60 ℃、相対湿度 85% 以下で使用すること。結露する場所や、腐食性のガスがある場所には"
        "設置しないこと。振動の大きい場所では、防振金具を併用する。",
    )
    s.line(60, y + 20, "端子の割り当て", size=10, kind="caption")
    cells = grid(
        [
            ("端子", "信号", "説明"),
            ("1", "V+", "電源入力"),
            ("2", "V-", "電源グランド"),
            ("3", "A", "Modbus の A 線"),
            ("4", "B", "Modbus の B 線"),
            ("5", "FG", "フレームグランド"),
        ]
    )
    y = s.table(60, y + 40, [60, 80, 220], cells, borders=False)
    s.line(50, y + 30, "5. 保守", size=13, kind="section_header")
    s.paragraph(
        50, y + 53, 495,
        "年1回の校正を推奨する。校正には基準温度計を使い、誤差が ±0.5 ℃ を超える場合は調整する。"
        "調整した内容は、保守記録に残す。",
    )
    s.line(285, 800, "2 / 2", size=8, kind="page_footer")
    s.field("周囲温度", "-20〜60 ℃")


def paper_en(s: Sheet) -> None:
    s.centered(50, "Lightweight Anomaly Detection for Industrial Sensor Streams", size=14, kind="title")
    s.centered(76, "A. Tanaka, M. Sato and K. Suzuki", size=10)
    s.centered(92, "Hokkaido Institute of Applied Systems", size=9)
    names = ("Sensors", "Edge filter", "Detector", "Alerts")
    nodes = [(name, 75 + 120 * i, 150, 85, 40) for i, name in enumerate(names)]
    s.diagram((60, 125, 535, 215), nodes, [(0, 1), (1, 2), (2, 3)])
    s.centered(225, "Figure 1: Overview of the detection pipeline.", size=9, kind="caption")

    x, width = 50, 237
    y = s.line(x, 255, "Abstract", size=12, kind="section_header") + 6
    y = s.paragraph(
        x, y, width,
        "Industrial equipment produces long streams of sensor readings, and most faults first appear as small "
        "changes in these signals. We describe a lightweight detector that runs on an edge device and raises an "
        "alert within a few milliseconds.",
        size=9.5,
    ) + 14
    y = s.line(x, y, "1 Introduction", size=12, kind="section_header") + 6
    y = s.paragraph(
        x, y, width,
        "Threshold rules are easy to deploy but miss slow drifts and react to harmless spikes. Deep models can "
        "learn richer patterns, yet they often need a server and a network connection that factories cannot "
        "always provide.",
        size=9.5,
    ) + 8
    s.paragraph(
        x, y, width,
        "Our goal is a method that fits in a small memory budget, keeps working when the network is down, and "
        "explains each alert with the signal that caused it.",
        size=9.5,
    )

    x = 308
    y = s.line(x, 255, "2 Method", size=12, kind="section_header") + 6
    y = s.paragraph(
        x, y, width,
        "The edge filter removes outliers with a running median. The detector then compares the filtered value "
        "with a short forecast and scores the difference against its recent variance.",
        size=9.5,
    ) + 14
    y = s.line(x, y, "3 Results", size=12, kind="section_header") + 6
    y = s.line(x, y, "Table 1: Detection quality and latency.", size=9, kind="caption") + 4
    cells = grid([("Model", "F1", "Latency (ms)"), ("Baseline", "0.812", "14.2"), ("Ours", "0.874", "6.8")])
    y = s.table(x, y, [100, 60, 77], cells, row_height=18, size=9)
    s.paragraph(
        x, y + 10, width,
        "Our detector improved the F1 score while using less than half of the latency of the baseline on the "
        "same device.",
        size=9.5,
    )
    s.line(50, 800, "Proceedings of the Workshop on Edge Analytics, 2026", size=8, kind="page_footer")
    s.field("Ours", "0.874")


def manual_ja(s: Sheet) -> None:
    s.line(50, 30, "TM-200 取扱説明書", size=8, kind="page_header")
    s.line(50, 60, "TM-200 の設置と起動", size=17, kind="title")
    s.line(50, 100, "接続図", size=13, kind="section_header")
    nodes = [("電源 DC 24V", 75, 160, 110, 45), ("TM-200 本体", 242, 150, 110, 65), ("温度センサ", 410, 160, 110, 45)]
    s.diagram((60, 125, 535, 240), nodes, [(0, 1), (2, 1)])
    s.centered(250, "図1 接続図", size=9, kind="caption")
    s.line(50, 280, "設置手順", size=13, kind="section_header")
    y = 305
    for step in (
        "1. 電源が切れていることを確認する。",
        "2. 本体を DIN レールに取り付ける。",
        "3. センサの配線を端子 1〜8 に接続する。",
        "4. 電源を入れ、状態ランプが緑色に点灯することを確認する。",
    ):
        y = s.line(60, y, step, kind="list_item") + 8
    s.line(50, y + 16, "状態表示", size=13, kind="section_header")
    cells = grid(
        [
            ("表示", "状態", "対処"),
            ("緑点灯", "正常", "不要"),
            ("黄点滅", "通信待ち", "上位機器との配線を確認する"),
            ("赤点灯", "センサ異常", "センサの断線を確認し、交換する"),
        ]
    )
    y = s.image_table(60, y + 42, [90, 130, 220], cells)
    s.line(50, y + 20, "注意: 通電中は端子に触れないこと。")
    s.line(295, 800, "3", size=8, kind="page_footer")
    s.field("電源", "DC 24V")
    s.field("緑点灯", "正常")


def form_ja(s: Sheet) -> None:
    s.centered(50, "作業報告書", size=19, kind="title")
    s.line(430, 85, "報告番号 WR-0388", size=9)
    cells = [
        (0, 0, 1, 1, "作業日"), (0, 1, 1, 1, "2026年6月15日"), (0, 2, 1, 1, "作業者"), (0, 3, 1, 1, "佐藤 花子"),
        (1, 0, 1, 1, "顧客名"), (1, 1, 1, 3, "株式会社青葉製作所"),
        (2, 0, 1, 1, "作業内容"), (2, 1, 1, 3, "TM-200 の定期点検と校正"),
        (3, 0, 1, 1, "開始時刻"), (3, 1, 1, 1, "9:30"), (3, 2, 1, 1, "終了時刻"), (3, 3, 1, 1, "12:00"),
        (4, 0, 1, 1, "交換部品"), (4, 1, 1, 3, "なし"),
        (5, 0, 1, 1, "費用（円）"), (5, 1, 1, 3, "24,800"),
    ]
    y = s.table(50, 105, [95, 150, 95, 155], cells, row_height=26, size=10)
    s.line(50, y + 25, "点検結果", size=13, kind="section_header")
    cells = grid(
        [
            ("点検項目", "判定", "備考"),
            ("外観", "良", "傷や汚れなし"),
            ("端子の緩み", "良", "増し締めを実施"),
            ("測定精度", "良", "誤差 +0.2 ℃"),
            ("通信", "良", "応答の遅れなし"),
        ]
    )
    y = s.table(50, y + 50, [180, 60, 255], cells, row_height=22)
    s.line(50, y + 30, "お客様確認欄:")
    s.line(50, 800, "様式 WR-2（2026年版）", size=8, kind="page_footer")
    s.field("作業日", "2026年6月15日")
    s.field("顧客名", "株式会社青葉製作所")
    s.field("開始時刻", "9:30")
    s.field("費用", "24,800")


def invoice_en(s: Sheet) -> None:
    s.line(50, 50, "Northwind Components Ltd.", size=13)
    s.line(440, 45, "INVOICE", size=20, kind="title")
    s.line(430, 80, "Invoice No: INV-2026-117", size=9)
    s.line(430, 95, "Date: June 3, 2026", size=9)
    s.line(50, 130, "Bill to: Aoba Manufacturing Co.")
    cells = grid(
        [
            ("Item", "Description", "Qty", "Unit Price", "Amount"),
            ("NW-01", "Pressure sensor", "4", "120.00", "480.00"),
            ("NW-07", "Relay module", "10", "35.50", "355.00"),
            ("NW-12", "Cable assembly", "8", "18.00", "144.00"),
        ]
    )
    cells += [
        (4, 0, 1, 4, "Subtotal"), (4, 4, 1, 1, "979.00"),
        (5, 0, 1, 4, "Tax (10%)"), (5, 4, 1, 1, "97.90"),
        (6, 0, 1, 4, "Total"), (6, 4, 1, 1, "1,076.90"),
    ]
    y = s.table(50, 165, [70, 195, 50, 90, 90], cells)
    s.line(50, y + 25, "Payment is due within 30 days of the invoice date.")
    s.line(50, 800, "Thank you for your business.", size=8, kind="page_footer")
    s.field("Invoice No", "INV-2026-117")
    s.field("Date", "June 3, 2026")
    s.field("Total", "1,076.90")


def report_ja(s: Sheet) -> None:
    s.line(470, 30, "社内資料", size=8, kind="page_header")
    s.line(50, 60, "2026年5月 設備保全 月次報告書", size=17, kind="title")
    s.line(50, 105, "1. 概況", size=13, kind="section_header")
    y = s.paragraph(
        50, 128, 495,
        "5月の設備稼働率は 97.8% で、4月から 1.2 ポイント改善した。計画外停止は2件で、いずれもセンサの配線の"
        "接触不良が原因だった。配線の固定を直した後は、再発していない。",
    )
    s.line(50, y + 20, "2. 指標", size=13, kind="section_header")
    cells = grid(
        [
            ("指標", "4月", "5月"),
            ("稼働率", "96.6%", "97.8%"),
            ("計画外停止（件）", "4", "2"),
            ("保全工数（時間）", "132", "118"),
        ]
    )
    y = s.table(50, y + 45, [200, 147, 148], cells, row_height=22)
    s.line(50, y + 25, "3. 今後の対応", size=13, kind="section_header")
    y += 50
    for item in (
        "・配線の固定方法を手順書に追記する。",
        "・予備センサの在庫を2個に増やす。",
        "・6月に全ラインの端子を点検する。",
    ):
        y = s.line(60, y, item, kind="list_item") + 8
    s.line(50, y + 16, "4. 対応の流れ", size=13, kind="section_header")
    nodes = [("点検", 75, y + 55, 100, 40), ("原因調査", 247, y + 55, 100, 40), ("対策", 420, y + 55, 100, 40)]
    s.diagram((60, y + 40, 535, y + 110), nodes, [(0, 1), (1, 2)])  # 図と中の要素の重なりを確かめる
    s.line(295, 800, "1", size=8, kind="page_footer")
    s.field("稼働率", "97.8%")
    s.field("計画外停止", "2")


DOCUMENTS = {
    "eval": [
        ("quotation_ja", "ja", "quotation", quotation_ja),
        ("spec_ja", "ja", "tech_spec", spec_ja),
        ("paper_en", "en", "paper", paper_en),
        ("manual_ja", "ja", "manual", manual_ja),
        ("form_ja", "ja", "form", form_ja),
    ],
    "dev": [("invoice_en", "en", "invoice", invoice_en), ("report_ja", "ja", "report", report_ja)],
}
# 区分ごとのスキャン版: (変種, 劣化の段階)
SCANS = {"eval": [("scan", "medium")], "dev": [("scan_weak", "weak"), ("scan_medium", "medium"), ("scan_strong", "strong")]}


def rotate_box(box: list[float], angle: float, width: int, height: int) -> list[float]:
    """PIL の rotate と同じ向き（見た目で反時計回り）に4隅を回し、外接矩形（0〜1）にする。"""
    radians = math.radians(angle)
    cos, sin = math.cos(radians), math.sin(radians)
    cx, cy = width / 2, height / 2
    xs, ys = [], []
    for x, y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3])):
        dx, dy = x * width - cx, y * height - cy
        xs.append((cx + dx * cos + dy * sin) / width)
        ys.append((cy - dx * sin + dy * cos) / height)
    return [round(min(max(v, 0.0), 1.0), 6) for v in (min(xs), min(ys), max(xs), max(ys))]


def scan(source: Path, target: Path, pages: list[dict], level: dict, rng: random.Random) -> list[dict]:
    """ページを画像にして劣化させた PDF を作り、回転に合わせて移した正解を返す。"""
    noise = np.random.default_rng(rng.getrandbits(32))
    document = pypdfium2.PdfDocument(source)
    images, truth = [], []
    for index, page in enumerate(pages):
        image = document[index].render(scale=SCAN_DPI / 72).to_pil().convert("L")
        angle = level["angle"] * rng.choice((-1, 1))
        image = image.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=255)
        if level["blur"]:
            image = image.filter(ImageFilter.GaussianBlur(level["blur"]))
        values = np.asarray(image, dtype=np.float32) + noise.normal(0, level["sigma"], (image.height, image.width))
        images.append(Image.fromarray(values.clip(0, 255).astype(np.uint8)))
        elements = [e | {"bbox": rotate_box(e["bbox"], angle, image.width, image.height)} for e in page["elements"]]
        truth.append(page | {"elements": elements})
    document.close()
    epoch = time.gmtime(0)  # 同じ種なら同じファイルになるように、日時を固定する。
    images[0].save(
        target, "PDF", resolution=SCAN_DPI, quality=level["quality"], save_all=True,
        append_images=images[1:], creationDate=epoch, modDate=epoch,
    )
    return truth


def write_truth(folder: Path, doc_id: str, lang: str, category: str, variant: str, pages: list, seed: int) -> None:
    data = {
        "schema_version": 1,
        "doc_id": doc_id,
        "lang": lang,
        "category": category,
        "variant": variant,
        "source": f"scripts/make_dataset.py seed={seed}",
        "pages": pages,
    }
    text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    (folder / "gt" / f"{doc_id}.json").write_text(text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="比較用の合成データと正解を作る")
    parser.add_argument("--out", type=Path, default=Path("data"))
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    pdfmetrics.registerFont(TTFont(FONT, str(font_path())))
    for split, documents in DOCUMENTS.items():
        folder = args.out / split
        (folder / "gt").mkdir(parents=True, exist_ok=True)
        for doc_id, lang, category, draw in documents:
            sheet = Sheet(folder / f"{doc_id}.pdf", lang)
            draw(sheet)
            sheet.canvas.save()
            write_truth(folder, doc_id, lang, category, "digital", sheet.pages, args.seed)
            for variant, level in SCANS[split]:
                scan_id = f"{doc_id}_{variant}"
                rng = random.Random(f"{args.seed}:{scan_id}")
                source, target = folder / f"{doc_id}.pdf", folder / f"{scan_id}.pdf"
                pages = scan(source, target, sheet.pages, LEVELS[level], rng)
                write_truth(folder, scan_id, lang, category, variant, pages, args.seed)


if __name__ == "__main__":
    main()
