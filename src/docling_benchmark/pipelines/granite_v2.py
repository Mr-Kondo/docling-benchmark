"""A: Granite Docling V2（Docling の VlmPipeline、Transformers）。"""

import re
import time
from pathlib import Path

from ..environment import device_for, dtype_for
from .base import PageOutput, count_elements, decide_status

# 固定版の VlmPipeline が DocLang を切り出す条件と同じ。
_DOCLANG_OPEN = re.compile(r"<doclang(?:\s[^>]*)?>")


def doclang_closed(raw: str) -> bool:
    return bool(_DOCLANG_OPEN.search(raw)) and raw.find("</doclang>", raw.find("<doclang")) >= 0


def judge(
    conversion: str, raw: str, n_elements: int, stop_reason: str, *, elapsed_s: float, limit_s: float
) -> tuple[str, list[str]]:
    """打ち切り（閉じた DocLang が無い）は、成功と返されても一部成功として扱う。"""
    warnings = []
    if not doclang_closed(raw) and (raw or conversion != "failure"):  # 出力の無い失敗は、打ち切りと呼ばない。
        if stop_reason == "unspecified" and elapsed_s >= limit_s:
            warnings.append("打ち切り疑い（timeout）")
        else:
            warnings.append(f"打ち切り: DocLang が閉じていない（停止理由: {stop_reason}）")
        if conversion == "success":
            conversion = "partial_success"
    return decide_status(conversion, n_elements), warnings


class GraniteV2:
    name = "granite_v2"

    def __init__(self, config: dict):
        self.settings = config["granite_v2"]
        self.timeout = config["benchmark"]["page_timeout_s"]

    def load(self) -> None:
        from docling.datamodel.accelerator_options import AcceleratorOptions
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import VlmConvertOptions, VlmPipelineOptions
        from docling.datamodel.vlm_engine_options import TransformersVlmEngineOptions
        from docling.document_converter import DocumentConverter, ImageFormatOption, PdfFormatOption
        from docling.pipeline.vlm_pipeline import VlmPipeline

        settings = self.settings
        size = settings["model_size"]
        device = device_for(settings["device"])
        dtype = dtype_for(settings["dtype"], device)
        vlm = VlmConvertOptions.from_preset(
            f"granite_docling_v2_{size}", engine_options=TransformersVlmEngineOptions(torch_dtype=dtype)
        )
        vlm.scale = settings["dpi"] / 72
        spec = vlm.model_spec.model_copy(deep=True)
        spec.revision = settings["revisions"][size]
        if settings["max_new_tokens"] is not None:
            spec.max_new_tokens = settings["max_new_tokens"]
        extra = {"max_time": self.timeout}
        if size == "500m":  # 2B には fine の経路が無い。
            extra["extra_processor_kwargs"] = {"fine_route": settings["fine_route"]}
        spec.extra_generation_config = spec.extra_generation_config | extra
        vlm.model_spec = spec
        options = VlmPipelineOptions(vlm_options=vlm, accelerator_options=AcceleratorOptions(device=device))
        # 画像の既定は標準パイプラインなので、PDF と画像の両方に VlmPipeline を登録する。
        formats = {
            InputFormat.PDF: PdfFormatOption(pipeline_cls=VlmPipeline, pipeline_options=options),
            InputFormat.IMAGE: ImageFormatOption(pipeline_cls=VlmPipeline, pipeline_options=options),
        }
        self.converter = DocumentConverter(allowed_formats=list(formats), format_options=formats)
        for input_format in formats:
            self.converter.initialize_pipeline(input_format)
        self._description = {
            "model": spec.default_repo_id,
            "model_size": size,
            "revision": spec.revision,
            "dtype": dtype,
            "device": device,
            "dpi": settings["dpi"],
            "fine_route": settings["fine_route"] if size == "500m" else None,
            "max_new_tokens": spec.max_new_tokens,
            "max_time_s": self.timeout,
        }

    def warmup(self, path: Path, page_no: int) -> None:
        self.convert_page(path, page_no)

    def convert_page(self, path: Path, page_no: int) -> PageOutput:
        started = time.perf_counter()
        result = self.converter.convert(path, page_range=(page_no, page_no), raises_on_error=False)
        elapsed = time.perf_counter() - started
        response = next((p.predictions.vlm_response for p in result.pages if p.predictions.vlm_response), None)
        raw = response.text if response else ""
        stop = response.stop_reason.value if response and response.stop_reason else "unspecified"
        status, warnings = judge(
            result.status.value, raw, count_elements(result.document), stop, elapsed_s=elapsed, limit_s=self.timeout
        )
        errors = [e.error_message for e in result.errors]
        if status == "partial":
            warnings += [f"停止理由: {stop}", *errors]
        return PageOutput(
            status,
            document=result.document,
            raw=raw or None,
            raw_ext="doclang.xml",
            errors=errors,
            warnings=warnings,
            info={"conversion": result.status.value, "stop_reason": stop, "doclang_closed": doclang_closed(raw)},
        )

    def describe(self) -> dict:
        return self._description
