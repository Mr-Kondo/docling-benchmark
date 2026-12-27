"""要素の枠を画像に描く。"""

from PIL import ImageDraw

_COLORS = {"table": "#f47230", "picture": "#00b894"}
_DEFAULT = "#257de0"


def draw_boxes(image, elements: list[dict]):
    """bbox（左上原点の割合）を持つ要素の枠を描いた複製を返す。大きさは変えない。"""
    drawn = image.convert("RGB")
    draw = ImageDraw.Draw(drawn)
    width, height = drawn.size
    for element in elements:
        if element.get("bbox"):
            x0, y0, x1, y1 = element["bbox"]
            box = [min(x0, x1) * width, min(y0, y1) * height, max(x0, x1) * width, max(y0, y1) * height]
            draw.rectangle(box, outline=_COLORS.get(element.get("type"), _DEFAULT), width=max(2, width // 400))
    return drawn
