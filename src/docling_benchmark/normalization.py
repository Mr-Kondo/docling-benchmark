"""DoclingDocument を共通形式（schema_version 1）にする。"""

from docling_core.types.doc import (
    ContentLayer,
    DocItemLabel,
    DoclingDocument,
    FormulaItem,
    ListItem,
    PictureItem,
    RichTableCell,
    TableItem,
)

_LAYERS = {ContentLayer.BODY, ContentLayer.FURNITURE}
_TYPES = {
    DocItemLabel.TITLE: "title",
    DocItemLabel.SECTION_HEADER: "section_header",
    DocItemLabel.TEXT: "text",
    DocItemLabel.PARAGRAPH: "text",
    DocItemLabel.REFERENCE: "text",
    DocItemLabel.HANDWRITTEN_TEXT: "text",
    DocItemLabel.CHECKBOX_SELECTED: "text",
    DocItemLabel.CHECKBOX_UNSELECTED: "text",
    DocItemLabel.LIST_ITEM: "list_item",
    DocItemLabel.FOOTNOTE: "footnote",
    DocItemLabel.CAPTION: "caption",
    DocItemLabel.TABLE: "table",
    DocItemLabel.DOCUMENT_INDEX: "table",
    DocItemLabel.PICTURE: "picture",
    DocItemLabel.CHART: "picture",
    DocItemLabel.FORMULA: "formula",
    DocItemLabel.CODE: "code",
    DocItemLabel.PAGE_HEADER: "page_header",
    DocItemLabel.PAGE_FOOTER: "page_footer",
}


def to_common(document: DoclingDocument, *, doc_id: str, page_no: int, method: str) -> dict:
    """1ページ分の文書を共通形式にする（bbox はページに対する 0〜1、左上原点）。"""
    items = [item for item, _ in document.iterate_items(traverse_pictures=True, included_content_layers=_LAYERS)]
    ancestors = {item.self_ref: _ancestors(item, document) for item in items}
    rich = {
        cell.ref.cref
        for table in document.tables
        for cell in table.data.table_cells
        if isinstance(cell, RichTableCell)
    }
    # セルの中身は表の一部なので、独立の要素にしない。
    items = [i for i in items if i.self_ref not in rich and not rich & ancestors[i.self_ref]]
    elements, placed = [], _captions(items, document)

    def emit(index: int) -> int:
        item = items[index]
        above, below = placed.get(item.self_ref, ([], []))
        elements.extend(filter(None, (_element(c, document) for c in above)))
        elements.extend(filter(None, [_element(item, document)]))
        index += 1
        while index < len(items) and item.self_ref in ancestors[items[index].self_ref]:
            index = emit(index)
        elements.extend(filter(None, (_element(c, document) for c in below)))
        return index

    moved = {c.self_ref for above, below in placed.values() for c in above + below}
    items = [i for i in items if i.self_ref not in moved]
    index = 0
    while index < len(items):
        index = emit(index)
    for order, element in enumerate(elements):
        element["order"] = order
        element["source"] = method

    page = document.pages.get(page_no) or next(iter(document.pages.values()), None)
    return {
        "schema_version": 1,
        "doc_id": doc_id,
        "page_no": page_no,
        "method": method,
        "page": {"width": page.size.width if page else None, "height": page.size.height if page else None},
        "coordinate_system": "relative_top_left",
        "elements": elements,
        "warnings": [],
    }


def _ancestors(item, document) -> set[str]:
    refs, parent = set(), item.parent
    while parent is not None:
        refs.add(parent.cref)
        parent = parent.resolve(document).parent
    return refs


def _captions(items: list, document) -> dict:
    """表と図の題と脚注を、親の上か下かで分ける。bbox が無ければ元の位置に残す。"""
    placed = {}
    for item in items:
        if not isinstance(item, (TableItem, PictureItem)):
            continue
        above, below = [], []
        top = _bbox(item, document)
        for ref in [*item.captions, *item.footnotes]:
            caption = ref.resolve(document)
            box = _bbox(caption, document)
            if top and box:
                (above if box[1] < top[1] else below).append(caption)
        placed[item.self_ref] = (above, below)
    return placed


def _bbox(item, document) -> list[float] | None:
    prov = getattr(item, "prov", None)
    if not prov or prov[0].page_no not in document.pages:
        return None
    size = document.pages[prov[0].page_no].size
    box = prov[0].bbox.to_top_left_origin(page_height=size.height)
    values = (box.l / size.width, box.t / size.height, box.r / size.width, box.b / size.height)
    return [round(min(max(v, 0.0), 1.0), 6) for v in values]


def _element(item, document) -> dict | None:
    kind = _TYPES.get(item.label, "other")
    table = None
    if isinstance(item, TableItem):
        text, table = "", _table(item, document)
    elif isinstance(item, PictureItem):
        text = ""
    elif isinstance(item, FormulaItem):
        text = item.text or item.orig
    elif hasattr(item, "text"):
        text = item.text
        if isinstance(item, ListItem) and item.marker and not text.startswith(item.marker):
            text = f"{item.marker} {text}"
    else:  # キー値の領域などは、中の文字があるときだけ残す。
        graph = getattr(item, "graph", None)
        text = " ".join(c.text for c in graph.cells) if graph else ""
        if not text:
            return None
    return {
        "type": kind,
        "text": text,
        "bbox": _bbox(item, document),
        "level": getattr(item, "level", 1),
        "table": table,
    }


def _subtree_text(node, document) -> list[str]:
    texts = [node.text] if getattr(node, "text", "") else []
    for ref in node.children:
        texts += _subtree_text(ref.resolve(document), document)
    return texts


def _table(item: TableItem, document) -> dict:
    """結合を含むセルと、どのセルも覆わない位置の空セル。"""
    data = item.data
    cells, covered = [], set()
    for c in data.table_cells:
        text = c.text
        if not text and isinstance(c, RichTableCell):
            text = " ".join(_subtree_text(c.ref.resolve(document), document))
        row, col = c.start_row_offset_idx, c.start_col_offset_idx
        row_end, col_end = c.end_row_offset_idx, c.end_col_offset_idx
        cells.append(_cell(row, col, row_end - row, col_end - col, text, c.column_header or c.row_header))
        covered |= {(r, k) for r in range(row, row_end) for k in range(col, col_end)}
    cells += [
        _cell(r, k, 1, 1, "", False)
        for r in range(data.num_rows)
        for k in range(data.num_cols)
        if (r, k) not in covered
    ]
    return {"num_rows": data.num_rows, "num_cols": data.num_cols, "cells": sorted(cells, key=lambda c: (c["row"], c["col"]))}


def _cell(row, col, row_span, col_span, text, header) -> dict:
    return {"row": row, "col": col, "row_span": row_span, "col_span": col_span, "text": text, "header": header}
