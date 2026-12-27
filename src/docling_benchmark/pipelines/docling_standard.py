"""B: Docling の標準パイプライン（テキスト抽出、OCR、レイアウト、表構造）。"""

import math
import os
from pathlib import Path

from ..environment import device_for
from ..inputs import sha256_of
from .base import PageOutput, count_elements, decide_status

_SCORES = ("parse_score", "layout_score", "table_score", "ocr_score", "mean_score", "low_score")


class DoclingStandard:
    name = "docling"

    def __init__(self, config: dict):
        self.settings = config["docling"]
        self.timeout = config["benchmark"]["page_timeout_s"]

    def load(self) -> None:
        from docling.datamodel.accelerator_options import AcceleratorOptions
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            EasyOcrOptions,
            LayoutObjectDetectionOptions,
            OcrMode,
            PdfPipelineOptions,
            TableFormerMode,
            TableStructureOptions,
            TesseractCliOcrOptions,
        )
        from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption
        from docling.models.stages.table_structure.table_structure_model import TableStructureModel

        settings = self.settings
        # TableFormer はタグ固定なので、解決した commit を想定値と照合する。
        commit = TableStructureModel.download_models().name
        if commit != settings["tableformer_commit"]:
            raise RuntimeError(f"TableFormer の commit が想定と違います: {commit}")
        device = device_for(settings["device"])
        layout = LayoutObjectDetectionOptions.from_preset("layout_heron_default")
        layout.model_spec.revision = settings["layout_revision"]
        mode = OcrMode.FULL_PAGE if settings["force_full_page_ocr"] else OcrMode.DEFAULT
        if settings["ocr_engine"] == "easyocr":
            ocr = EasyOcrOptions(
                lang=list(settings["ocr_languages"]),
                model_storage_directory=settings["ocr_model_dir"],
                mode=mode,
            )
        else:
            ocr = TesseractCliOcrOptions(lang=["jpn", "eng"], mode=mode)
        options = PdfPipelineOptions(
            accelerator_options=AcceleratorOptions(device=device),
            document_timeout=self.timeout,
            ocr_options=ocr,
            layout_options=layout,
            table_structure_options=TableStructureOptions(mode=TableFormerMode(settings["table_mode"])),
        )
        formats = {
            InputFormat.PDF: PdfFormatOption(pipeline_options=options),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=options),
        }
        self.converter = DocumentConverter(allowed_formats=list(formats), format_options=formats)
        for input_format in formats:
            self.converter.initialize_pipeline(input_format)

        weights = Path(settings["ocr_model_dir"]) if settings["ocr_model_dir"] else _easyocr_dir()
        easyocr = settings["ocr_engine"] == "easyocr"
        self._description = {
            "layout_model": layout.model_spec.repo_id,
            "layout_revision": layout.model_spec.revision,
            "tableformer_commit": commit,
            "table_mode": settings["table_mode"],
            "ocr_engine": settings["ocr_engine"],
            "ocr_languages": list(ocr.lang),
            "force_full_page_ocr": settings["force_full_page_ocr"],
            "ocr_weights": {p.name: sha256_of(p) for p in sorted(weights.glob("*.pth"))} if easyocr else {},
            "device": device,
        }

    def warmup(self, path: Path, page_no: int) -> None:
        self.convert_page(path, page_no)

    def convert_page(self, path: Path, page_no: int) -> PageOutput:
        result = self.converter.convert(path, page_range=(page_no, page_no), raises_on_error=False)
        status = decide_status(result.status.value, count_elements(result.document))
        errors = [e.error_message for e in result.errors]
        return PageOutput(
            status,
            document=result.document,
            raw=result.document.export_to_dict(),
            errors=errors,
            warnings=list(errors) if status == "partial" else [],
            info={"conversion": result.status.value, "confidence": _scores(result.confidence.pages.get(page_no))},
        )

    def describe(self) -> dict:
        return self._description


def _scores(confidence) -> dict | None:
    """ページの信頼度。NaN（値が無い）は null にする。"""
    if confidence is None:
        return None
    values = {name: float(getattr(confidence, name)) for name in _SCORES}
    return {name: value if math.isfinite(value) else None for name, value in values.items()}


def _easyocr_dir() -> Path:
    base = os.environ.get("EASYOCR_MODULE_PATH") or os.environ.get("MODULE_PATH") or "~/.EasyOCR"
    return Path(base).expanduser() / "model"
