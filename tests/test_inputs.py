"""入力の列挙と画像化（U-03）。"""

import unicodedata

import pypdfium2
import pytest
from PIL import Image

from docling_benchmark.config import ConfigError
from docling_benchmark.inputs import copy_inputs, discover, image_warnings, render_page


def pdf(path, pages=1, size=(200, 300)):
    doc = pypdfium2.PdfDocument.new()
    for _ in range(pages):
        doc.new_page(*size)
    doc.save(path)
    return path


def png(path, size=(40, 20), **kwargs):
    Image.new("RGB", size, "white").save(path, **kwargs)
    return path


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "in").mkdir()
    return tmp_path / "in"


def test_names_become_nfc_document_ids(folder):
    name = unicodedata.normalize("NFD", "見積 書が")
    pdf(folder / f"{name}.pdf", pages=2)
    png(folder / "scan.png")
    docs, unsupported = discover(folder)
    assert [(d.doc_id, d.pages) for d in docs] == [("scan", 1), ("見積 書が", 2)]
    assert unsupported == []
    assert len(docs[0].sha256) == 64


def test_tiff_frames_are_pages(folder):
    Image.new("L", (10, 10)).save(folder / "two.tif", save_all=True, append_images=[Image.new("L", (10, 10))])
    assert discover(folder)[0][0].pages == 2


def test_other_files_are_unsupported_and_hidden_files_and_folders_are_skipped(folder):
    (folder / "memo.docx").write_bytes(b"x")
    (folder / ".DS_Store").write_bytes(b"x")
    (folder / "gt").mkdir()
    docs, unsupported = discover(folder)
    assert docs == []
    assert [p.name for p in unsupported] == ["memo.docx"]


def test_links_pointing_outside_the_folder_are_skipped(folder, tmp_path):
    pdf(tmp_path / "outside.pdf")
    (folder / "link.pdf").symlink_to(tmp_path / "outside.pdf")
    assert discover(folder) == ([], [])


@pytest.mark.parametrize("name", ["a.docx", "a.PDF"])
def test_duplicate_document_ids_are_errors(folder, name):
    png(folder / "a.png")
    (folder / name).write_bytes(pdf(folder.parent / "src.pdf").read_bytes())
    with pytest.raises(ConfigError, match="a"):
        discover(folder)


def test_unreadable_pdf_is_an_error_that_names_it(folder):
    (folder / "broken.pdf").write_bytes(b"not a pdf")
    with pytest.raises(ConfigError, match="broken.pdf"):
        discover(folder)


def test_missing_input_folder_is_an_error(tmp_path):
    with pytest.raises(ConfigError):
        discover(tmp_path / "none")


def test_rendered_pages_follow_exif_orientation(folder):
    exif = Image.Exif()
    exif[0x0112] = 6  # 右に90度回して表示する
    png(folder / "photo.jpg", size=(40, 20), exif=exif)
    assert render_page(folder / "photo.jpg", 1, dpi=144).size == (20, 40)


def test_pdf_pages_are_rendered_at_the_dpi(folder):
    pdf(folder / "a.pdf", size=(72, 144))
    assert render_page(folder / "a.pdf", 1, dpi=144).size == (144, 288)


def test_images_without_dpi_get_a_warning(folder):
    assert image_warnings(png(folder / "no.png")) == ["DPI 情報が無いので 72 DPI とみなされます: no.png"]
    assert image_warnings(png(folder / "yes.png", dpi=(150, 150))) == []
    assert image_warnings(pdf(folder / "a.pdf")) == []


def test_copied_inputs_keep_names_and_hashes(folder, tmp_path):
    pdf(folder / "a.pdf")
    (folder / "b.docx").write_bytes(b"x")
    docs, unsupported = discover(folder)
    copied, others = copy_inputs(docs, unsupported, tmp_path / "run" / "inputs")
    assert [(d.doc_id, d.sha256, d.path.parent) for d in copied] == [("a", docs[0].sha256, tmp_path / "run" / "inputs")]
    assert [p.read_bytes() for p in others] == [b"x"]
