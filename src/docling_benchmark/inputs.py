"""入力の列挙、ハッシュ、ページ数、画像化。"""

import hashlib
import logging
import shutil
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path

import pypdfium2
from PIL import Image, ImageOps

from .config import ConfigError

_log = logging.getLogger(__name__)
SUFFIXES = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")


@dataclass(frozen=True)
class InputDoc:
    doc_id: str
    path: Path
    sha256: str
    pages: int


def doc_id_of(path: Path) -> str:
    return unicodedata.normalize("NFC", path.stem)


def sha256_of(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _page_count(path: Path) -> int:
    try:
        if path.suffix.lower() == ".pdf":
            pdf = pypdfium2.PdfDocument(path)
            try:
                return len(pdf)
            finally:
                pdf.close()
        with Image.open(path) as image:
            return getattr(image, "n_frames", 1) if path.suffix.lower() in (".tif", ".tiff") else 1
    except Exception as exc:
        raise ConfigError(f"入力を開けません: {path.name}: {exc}") from exc


def discover(input_dir: Path) -> tuple[list[InputDoc], list[Path]]:
    """直下のファイルを、対応する形式の文書と未対応のファイルに分ける（. で始まる名前は除く）。"""
    root = Path(input_dir)
    if not root.is_dir():
        raise ConfigError(f"入力フォルダーがありません: {root}")
    docs, unsupported, names = [], [], {}
    for path in sorted(root.iterdir()):
        if path.name.startswith(".") or not path.is_file():
            continue
        if not path.resolve().is_relative_to(root.resolve()):
            _log.warning("入力の外を指すリンクを除きます: %s", path.name)
            continue
        doc_id = doc_id_of(path)
        if doc_id in names:
            raise ConfigError(f"doc_id が重複しています: {names[doc_id]} と {path.name}")
        names[doc_id] = path.name
        if path.suffix.lower() in SUFFIXES:
            docs.append(InputDoc(doc_id, path, sha256_of(path), _page_count(path)))
        else:
            unsupported.append(path)
    return docs, unsupported


def copy_inputs(docs: list[InputDoc], unsupported: list[Path], dest: Path) -> tuple[list[InputDoc], list[Path]]:
    """開始時の入力を run に複製する。ハッシュは複製から取る（全方式と再開は複製を読む）。"""
    dest.mkdir(parents=True, exist_ok=True)
    copied = []
    for doc in docs:
        target = dest / doc.path.name
        shutil.copyfile(doc.path, target)
        copied.append(replace(doc, path=target, sha256=sha256_of(target)))
    others = [dest / p.name for p in unsupported]
    for source, target in zip(unsupported, others, strict=True):
        shutil.copyfile(source, target)
    return copied, others


def render_page(path: Path, page_no: int, dpi: int) -> Image.Image:
    """表示とインク率に使う画像。PDF は dpi で描き、画像は EXIF の向きを反映する。"""
    if path.suffix.lower() == ".pdf":
        pdf = pypdfium2.PdfDocument(path)
        try:
            return pdf[page_no - 1].render(scale=dpi / 72).to_pil().convert("RGB")
        finally:
            pdf.close()
    with Image.open(path) as image:
        image.seek(page_no - 1)
        return ImageOps.exif_transpose(image).convert("RGB")


def image_warnings(path: Path) -> list[str]:
    """DPI の無い画像は Docling が 72 DPI とみなすので、知らせる。"""
    if path.suffix.lower() == ".pdf":
        return []
    with Image.open(path) as image:
        if image.info.get("dpi"):
            return []
    return [f"DPI 情報が無いので 72 DPI とみなされます: {path.name}"]
