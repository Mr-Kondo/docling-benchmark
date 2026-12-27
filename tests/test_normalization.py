"""共通形式への変換（U-04）。"""

from docling_core.types.doc import (
    BoundingBox,
    ContentLayer,
    CoordOrigin,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    RichTableCell,
    Size,
    TableCell,
    TableData,
)

from docling_benchmark.normalization import to_common

WIDTH, HEIGHT = 200.0, 400.0


def prov(left, top, right, bottom, page=2, origin=CoordOrigin.TOPLEFT):
    return ProvenanceItem(
        page_no=page, bbox=BoundingBox(l=left, t=top, r=right, b=bottom, coord_origin=origin), charspan=(0, 0)
    )


def cell(row, col, text, row_span=1, col_span=1, **kwargs):
    return TableCell(
        start_row_offset_idx=row,
        end_row_offset_idx=row + row_span,
        start_col_offset_idx=col,
        end_col_offset_idx=col + col_span,
        row_span=row_span,
        col_span=col_span,
        text=text,
        **kwargs,
    )


def document():
    doc = DoclingDocument(name="page_2")
    doc.add_page(page_no=2, size=Size(width=WIDTH, height=HEIGHT))
    return doc


def convert(doc):
    return to_common(doc, doc_id="quote", page_no=2, method="docling")


def test_header_and_page_metadata_with_bottom_left_boxes():
    doc = document()
    doc.add_text(
        label=DocItemLabel.TEXT,
        text="本文",
        prov=prov(20, 360, 100, 320, origin=CoordOrigin.BOTTOMLEFT),
    )
    common = convert(doc)
    assert common["schema_version"] == 1
    assert (common["doc_id"], common["page_no"], common["method"]) == ("quote", 2, "docling")
    assert common["page"] == {"width": WIDTH, "height": HEIGHT}
    assert common["coordinate_system"] == "relative_top_left"
    assert common["elements"] == [
        {
            "type": "text",
            "text": "本文",
            "bbox": [0.1, 0.1, 0.5, 0.2],
            "order": 0,
            "level": 1,
            "source": "docling",
            "table": None,
        }
    ]


def test_list_markers_headings_furniture_and_empty_boxes():
    doc = document()
    doc.add_text(label=DocItemLabel.PAGE_HEADER, text="社外秘", content_layer=ContentLayer.FURNITURE)
    doc.add_heading(text="章", level=2)
    group = doc.add_list_group()
    doc.add_list_item(text="項目", marker="•", parent=group)
    doc.add_list_item(text="- 済み", marker="-", parent=group)
    doc.add_formula(text="", orig="E=mc^2")
    elements = convert(doc)["elements"]
    assert [(e["type"], e["text"], e["level"], e["bbox"]) for e in elements] == [
        ("page_header", "社外秘", 1, None),
        ("section_header", "章", 2, None),
        ("list_item", "• 項目", 1, None),
        ("list_item", "- 済み", 1, None),
        ("formula", "E=mc^2", 1, None),
    ]


def test_table_cells_spans_and_uncovered_positions():
    doc = document()
    data = TableData(num_rows=2, num_cols=3, table_cells=[cell(0, 0, "品名", row_span=2), cell(0, 1, "価格", column_header=True)])
    doc.add_table(data=data, prov=prov(0, 0, 200, 100))
    table = convert(doc)["elements"][0]["table"]
    assert (table["num_rows"], table["num_cols"]) == (2, 3)
    assert table["cells"] == [
        {"row": 0, "col": 0, "row_span": 2, "col_span": 1, "text": "品名", "header": False},
        {"row": 0, "col": 1, "row_span": 1, "col_span": 1, "text": "価格", "header": True},
        {"row": 0, "col": 2, "row_span": 1, "col_span": 1, "text": "", "header": False},
        {"row": 1, "col": 1, "row_span": 1, "col_span": 1, "text": "", "header": False},
        {"row": 1, "col": 2, "row_span": 1, "col_span": 1, "text": "", "header": False},
    ]


def test_captions_go_before_or_after_by_position_and_picture_text_is_kept():
    doc = document()
    table = doc.add_table(data=TableData(num_rows=1, num_cols=1, table_cells=[cell(0, 0, "x")]), prov=prov(0, 100, 200, 140))
    above = doc.add_text(label=DocItemLabel.CAPTION, text="表1", parent=table, prov=prov(0, 80, 100, 90))
    note = doc.add_text(label=DocItemLabel.FOOTNOTE, text="注", parent=table, prov=prov(0, 150, 100, 160))
    table.captions.append(above.get_ref())
    table.footnotes.append(note.get_ref())
    picture = doc.add_picture(prov=prov(0, 200, 200, 300))
    below = doc.add_text(label=DocItemLabel.CAPTION, text="図1", parent=picture, prov=prov(0, 310, 100, 320))
    doc.add_text(label=DocItemLabel.TEXT, text="図の中", parent=picture, prov=prov(10, 210, 50, 220))
    picture.captions.append(below.get_ref())
    doc.add_text(label=DocItemLabel.TEXT, text="後の本文", prov=prov(0, 330, 100, 340))
    elements = convert(doc)["elements"]
    assert [(e["type"], e["text"]) for e in elements] == [
        ("caption", "表1"),
        ("table", ""),
        ("footnote", "注"),
        ("picture", ""),
        ("text", "図の中"),
        ("caption", "図1"),
        ("text", "後の本文"),
    ]
    assert [e["order"] for e in elements] == list(range(7))


def test_rich_cell_content_is_not_counted_twice():
    doc = document()
    table = doc.add_table(data=TableData(num_rows=1, num_cols=2, table_cells=[]), prov=prov(0, 0, 200, 100))
    group = doc.add_group(parent=table)
    doc.add_text(label=DocItemLabel.TEXT, text="一", parent=group)
    doc.add_text(label=DocItemLabel.TEXT, text="二", parent=group)
    rich = RichTableCell(
        start_row_offset_idx=0,
        end_row_offset_idx=1,
        start_col_offset_idx=0,
        end_col_offset_idx=1,
        text="",
        ref=group.get_ref(),
    )
    table.data.table_cells = [rich, cell(0, 1, "三")]
    elements = convert(doc)["elements"]
    assert [e["type"] for e in elements] == ["table"]
    assert [c["text"] for c in elements[0]["table"]["cells"]] == ["一 二", "三"]


def test_an_empty_document_has_no_elements_or_page_size():
    common = to_common(DoclingDocument(name="x"), doc_id="d", page_no=1, method="granite_v2")
    assert common["elements"] == []
    assert common["page"] == {"width": None, "height": None}
