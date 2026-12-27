"""A、B、C の結合テスト（I-01〜I-04）。実モデルを使うので、RUN_MODEL_TESTS=1 のときだけ動く。"""

import os
from pathlib import Path

import pytest

if not os.environ.get("RUN_MODEL_TESTS"):
    pytest.skip("実モデルの結合テストは RUN_MODEL_TESTS=1 で実行する", allow_module_level=True)

import pypdfium2
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

from docling_benchmark.config import DEFAULTS, load_config
from docling_benchmark.evaluation.structure import iou
from docling_benchmark.normalization import to_common
from docling_benchmark.pipelines import create
from docling_benchmark.pipelines.hybrid import Hybrid

CONFIGS = Path(__file__).resolve().parents[2] / "configs"
ROWS = [
    ["品番", "品名", "数量", "単価（円）", "金額（円）"],
    ["AX-100", "温度センサ", "12", "1,500", "18,000"],
    ["BX-205", "制御基板", "3", "12,800", "38,400"],
]


def draw_quote(c):
    """御見積書のページを描き、表の bbox（ページに対する 0〜1、左上原点）を返す。"""
    width, height = A4
    c.setFont("ipaexg", 18)
    c.drawString(50, height - 60, "御見積書")
    c.setFont("ipaexg", 10)
    c.drawString(50, height - 90, "下記のとおりお見積り申し上げます。")
    table = Table(ROWS, colWidths=[70, 180, 50, 80, 80])
    table.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "ipaexg", 10), ("GRID", (0, 0), (-1, -1), 0.6, colors.black)]))
    table_width, table_height = table.wrapOn(c, width, height)
    table.drawOn(c, 50, height - 120 - table_height)
    return [50 / width, 120 / height, (50 + table_width) / width, (120 + table_height) / height]


@pytest.fixture(scope="module")
def inputs(tmp_path_factory):
    import matplotlib_fontja

    pdfmetrics.registerFont(TTFont("ipaexg", str(next(Path(matplotlib_fontja.__file__).parent.rglob("ipaexg.ttf")))))
    folder = tmp_path_factory.mktemp("inputs")
    pdf = canvas.Canvas(str(folder / "quote.pdf"), pagesize=A4)
    pdf.setFont("ipaexg", 12)
    pdf.drawString(50, A4[1] - 60, "添付の御見積書をご確認ください。")
    pdf.showPage()
    table_box = draw_quote(pdf)
    pdf.save()
    document = pypdfium2.PdfDocument(folder / "quote.pdf")
    document[1].render(scale=2).to_pil().save(folder / "quote.png", dpi=(144, 144))
    document.close()
    return folder, table_box


def settings(**overrides):
    device = os.environ.get("MODEL_DEVICE", "cpu")  # Colab の GPU では cuda を渡す。
    config = load_config(CONFIGS / "benchmark.yaml", [f"docling.device={device}", f"granite_v2.device={device}"])
    assert config["docling"]["layout_revision"] == DEFAULTS["docling"]["layout_revision"]
    for section, values in overrides.items():
        config[section] |= values
    return config


@pytest.fixture(scope="module")
def docling_method():
    method = create("docling", settings())
    method.load()
    return method


@pytest.fixture(scope="module")
def granite_method():
    method = create("granite_v2", settings())
    method.load()
    return method


def tables(output, page_no):
    common = to_common(output.document, doc_id="quote", page_no=page_no, method="x")
    return common, [e for e in common["elements"] if e["type"] == "table"]


def cell_texts(table):
    return {c["text"].replace(" ", "") for c in table["table"]["cells"]}


def test_i01_docling_reads_japanese_text_and_tables(inputs, docling_method):
    folder, _ = inputs
    output = docling_method.convert_page(folder / "quote.pdf", 2)
    assert output.status == "ok", output.errors
    common, found = tables(output, 2)
    assert "御見積書" in "".join(e["text"] for e in common["elements"]).replace(" ", "")
    assert found and {"AX-100", "温度センサ", "18,000"} <= cell_texts(found[0])
    assert output.raw["pages"]
    assert 0 <= output.info["confidence"]["mean_score"] <= 1
    described = docling_method.describe()
    assert described["layout_revision"] == DEFAULTS["docling"]["layout_revision"]
    assert described["tableformer_commit"] == DEFAULTS["docling"]["tableformer_commit"]
    assert any(name.startswith("japanese") for name in described["ocr_weights"])


def test_i01_wrong_tableformer_commit_is_a_load_failure():
    method = create("docling", settings(docling={"tableformer_commit": "0" * 40}))
    with pytest.raises(RuntimeError, match="TableFormer"):
        method.load()


def test_i02_granite_saves_doclang_and_passes_generation_options(inputs, granite_method, monkeypatch):
    from docling.models.inference_engines.vlm.transformers_engine import TransformersVlmEngine

    seen = []
    original = TransformersVlmEngine.predict_batch

    def spy(engine, batch):
        seen.append((batch[0].extra_generation_config, str(engine.vlm_model.dtype)))
        return original(engine, batch)

    monkeypatch.setattr(TransformersVlmEngine, "predict_batch", spy)
    folder, _ = inputs
    output = granite_method.convert_page(folder / "quote.pdf", 2)
    assert output.status == "ok", (output.errors, output.warnings)
    assert "<doclang" in output.raw and output.raw_ext == "doclang.xml"
    _, found = tables(output, 2)
    assert found and "AX-100" in cell_texts(found[0])
    config, dtype = seen[0]
    assert config["extra_processor_kwargs"]["fine_route"] == "auto"
    assert config["max_time"] == DEFAULTS["benchmark"]["page_timeout_s"]
    assert dtype == "torch.float32"
    assert granite_method.describe()["revision"] == DEFAULTS["granite_v2"]["revisions"]["500m"]


@pytest.mark.parametrize("name", ["docling_method", "granite_method"])
@pytest.mark.parametrize(("file", "page_no"), [("quote.png", 1), ("quote.pdf", 2)])
def test_i04_png_and_second_pdf_page(request, inputs, name, file, page_no):
    folder, table_box = inputs
    output = request.getfixturevalue(name).convert_page(folder / file, page_no)
    assert output.status == "ok", (output.errors, output.warnings)
    common, found = tables(output, page_no)
    assert found and iou(found[0]["bbox"], table_box) >= 0.5, found and found[0]["bbox"]
    assert common["page"]["width"] == pytest.approx(A4[0], abs=1)
    assert common["page"]["height"] == pytest.approx(A4[1], abs=1)
    if name == "granite_method":
        assert "<doclang" in output.raw


def test_i03_hybrid_calls_a_when_a_rule_fires(inputs, docling_method, granite_method):
    folder, _ = inputs
    config = settings()
    config["hybrid"]["rules"]["low_confidence"]["min_mean_score"] = 1.01  # しきい値を上書きして発火させる
    output = Hybrid(config, docling=docling_method, granite=granite_method).convert_page(folder / "quote.pdf", 2)
    info = output.info["hybrid"]
    assert info["rules"] == ["low_confidence"] and info["a_called"] and info["a_succeeded"]
    assert info["adopted"] == "granite_v2", info["rejections"]
    assert output.status == "ok" and output.common["source"] == "granite_v2"
    assert {element["source"] for element in output.common["elements"]} == {"granite_v2"}
    assert "<doclang" in output.raw["granite_v2"] and output.raw["docling"]["pages"]
