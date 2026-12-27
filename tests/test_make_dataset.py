"""データセットの生成（U-23）。"""

import importlib.util
import subprocess
import sys
from pathlib import Path

import numpy as np
import pypdfium2
import pytest
from PIL import Image, ImageDraw, ImageFilter

from docling_benchmark.evaluation.aggregate import load_ground_truth

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "make_dataset.py"


def generate(folder):
    subprocess.run([sys.executable, str(SCRIPT), "--out", str(folder), "--seed", "1"], check=True)


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    folder = tmp_path_factory.mktemp("data")
    generate(folder)
    return folder


def page_counts(folder):
    counts = {}
    for path in sorted(folder.glob("*.pdf")):
        document = pypdfium2.PdfDocument(path)
        counts[path.stem] = len(document)
        document.close()
    return counts


def test_same_seed_same_ground_truth(data, tmp_path):
    generate(tmp_path)
    for split in ("eval", "dev"):
        names = sorted(p.name for p in (data / split / "gt").glob("*.json"))
        assert names == sorted(p.name for p in (tmp_path / split / "gt").glob("*.json"))
        for name in names:
            assert (data / split / "gt" / name).read_bytes() == (tmp_path / split / "gt" / name).read_bytes()


def test_pages_variants_and_valid_ground_truth(data):
    for split, total in (("eval", 12), ("dev", 8)):
        counts = page_counts(data / split)
        assert sum(counts.values()) == total
        truth = load_ground_truth(data / split / "gt", counts)  # bbox の範囲や表の格子も検査する
        assert set(truth) == set(counts)
    assert page_counts(data / "eval")["spec_ja"] == 2
    dev = load_ground_truth(data / "dev" / "gt", page_counts(data / "dev"))
    assert {t["variant"] for t in dev.values()} == {"digital", "scan_weak", "scan_medium", "scan_strong"}


def test_only_scans_lack_a_text_layer(data):
    for split in ("eval", "dev"):
        for path in sorted((data / split).glob("*.pdf")):
            document = pypdfium2.PdfDocument(path)
            text = "".join(document[i].get_textpage().get_text_range() for i in range(len(document)))
            document.close()
            assert (text.strip() == "") == ("_scan" in path.stem), path.name


def test_boxes_cover_the_ink(data):
    """正解の枠が、画像の文字や線と重なる（傾けたページも）。"""
    for split in ("eval", "dev"):
        counts = page_counts(data / split)
        truth = load_ground_truth(data / split / "gt", counts)
        for doc_id in counts:
            document = pypdfium2.PdfDocument(data / split / f"{doc_id}.pdf")
            for page_no, page in truth[doc_id]["pages"].items():
                image = document[page_no - 1].render(scale=150 / 72).to_pil().convert("L")
                dark = np.asarray(image.filter(ImageFilter.MedianFilter(3))) < 140  # 中央値でノイズを除く
                mask = np.zeros_like(dark)
                height, width = dark.shape
                for element in page["elements"]:
                    x0, y0, x1, y1 = element["bbox"]
                    rows = slice(max(int(y0 * height) - 3, 0), int(y1 * height) + 4)
                    mask[rows, max(int(x0 * width) - 3, 0) : int(x1 * width) + 4] = True
                assert dark.sum() > 500, (doc_id, page_no)
                assert (dark & mask).sum() / dark.sum() > 0.95, (doc_id, page_no)
            document.close()


def test_rotate_box_follows_the_image_rotation():
    spec = importlib.util.spec_from_file_location("make_dataset", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    image = Image.new("L", (1000, 1400), 255)
    ImageDraw.Draw(image).rectangle([100, 1200, 299, 1239], fill=0)
    ys, xs = np.nonzero(np.asarray(image.rotate(5, fillcolor=255)) < 128)
    observed = [xs.min() / 1000, ys.min() / 1400, (xs.max() + 1) / 1000, (ys.max() + 1) / 1400]
    predicted = module.rotate_box([0.1, 1200 / 1400, 0.3, 1240 / 1400], 5, 1000, 1400)
    assert predicted == pytest.approx(observed, abs=0.003)
