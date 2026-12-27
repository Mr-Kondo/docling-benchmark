"""方式の共通インターフェースと、状態の決め方。"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from docling_core.types.doc import ContentLayer

from ..normalization import to_common


@dataclass
class PageOutput:
    status: str  # ok / partial / failed / unsupported
    document: object | None = None  # DoclingDocument
    raw: str | dict | None = None  # 原出力（辞書は JSON で保存する）
    raw_ext: str = "json"
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: dict = field(default_factory=dict)  # 停止理由、信頼度、判定、区間時間
    common: dict | None = None  # 無ければ、runner が document から作る


class Method(Protocol):
    name: str

    def load(self) -> None: ...
    def warmup(self, path: Path, page_no: int) -> None: ...
    def convert_page(self, path: Path, page_no: int) -> PageOutput: ...
    def describe(self) -> dict: ...


def count_elements(document) -> int:
    """本文と柱（furniture）の要素の数。"""
    layers = {ContentLayer.BODY, ContentLayer.FURNITURE}
    return sum(1 for _ in document.iterate_items(traverse_pictures=True, included_content_layers=layers))


def common_of(output: PageOutput, doc_id: str, page_no: int, method: str) -> dict | None:
    """方式の出力の共通形式。方式が持たなければ document から作る。"""
    if output.common is not None or output.document is None:
        return output.common
    common = to_common(output.document, doc_id=doc_id, page_no=page_no, method=method)
    return common | {"warnings": list(output.warnings)}


def decide_status(conversion: str, n_elements: int) -> str:
    """Docling の変換の状態と要素の数で決める。例外と未対応は呼ぶ側が扱う。"""
    if conversion == "success":
        return "ok"
    if conversion == "partial_success" and n_elements:
        return "partial"
    return "failed"
