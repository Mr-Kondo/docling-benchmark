"""A: Granite Docling V2（Docling の VlmPipeline、Transformers）。"""

import re

from .base import decide_status

# 固定版の VlmPipeline が DocLang を切り出す条件と同じ。
_DOCLANG_OPEN = re.compile(r"<doclang(?:\s[^>]*)?>")


def doclang_closed(raw: str) -> bool:
    return bool(_DOCLANG_OPEN.search(raw)) and raw.find("</doclang>", raw.find("<doclang")) >= 0


def judge(
    conversion: str, raw: str, n_elements: int, stop_reason: str, *, elapsed_s: float, limit_s: float
) -> tuple[str, list[str]]:
    """打ち切り（閉じた DocLang が無い）は、成功と返されても一部成功として扱う。"""
    warnings = []
    if not doclang_closed(raw):
        if stop_reason == "unspecified" and elapsed_s >= limit_s:
            warnings.append("打ち切り疑い（timeout）")
        else:
            warnings.append(f"打ち切り: DocLang が閉じていない（停止理由: {stop_reason}）")
        if conversion == "success":
            conversion = "partial_success"
    return decide_status(conversion, n_elements), warnings
