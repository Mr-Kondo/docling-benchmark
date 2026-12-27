"""文字の指標（評価の規則の版 2）。"""

import re
import unicodedata
from collections import Counter

# 日本語と中国語の文字（記号、仮名、漢字の拡張を含む）。1文字を1トークンにする。
_CJK = "\u3001-\u303f\u3040-\u30ff\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002fa1f"
_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"))
_SPACE_AT_CJK = re.compile(f"(?<=[{_CJK}]) | (?=[{_CJK}])")
_TOKEN = re.compile(f"[{_CJK}]|[^\\s{_CJK}]+")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
# 負の符号は △▲ か、数字の前の「-」。英数字や % の直後（日付、型番）の「-」は区切り。
_SIGN = re.compile(r"(?:[△▲] ?|(?<![0-9A-Za-z%])-)(?=\d)")
# 両側が同じ単位で、空白の無い「-」は範囲の区切り（9時-17時、1,500円-2,000円、9時30分-17時30分）。
_UNIT = "[\u3040-\u30ff\u4e00-\u9fff]{1,2}"
_RANGE = re.compile(rf"(\d({_UNIT}))-(?=(?:[\d,.]+{_UNIT})*?[\d,.]+\2)")
_NUMBER = re.compile("\u2212?\\d+(?:\\.\\d+)?")


def _unify(text: str) -> str:
    """N のうち、日本語の隣の空白を除く前まで。"""
    text = unicodedata.normalize("NFKC", text).replace("\u301c", "~").replace("\u2212", "-")
    return " ".join(text.translate(_ZERO_WIDTH).split())


def normalize(text: str) -> str:
    """文字の正規化 N。"""
    return _SPACE_AT_CJK.sub("", _unify(text))


def tokenize(text: str) -> list[str]:
    return _TOKEN.findall(normalize(text))


def ordered(elements: list[dict]) -> list[dict]:
    """order の順。正解のように order が無ければ、並びの順。"""
    return [e for _, e in sorted(enumerate(elements), key=lambda p: p[1].get("order", p[0]))]


def cell_text(table: dict) -> str:
    cells = sorted(table["cells"], key=lambda c: (c["row"], c["col"]))
    return " ".join(c["text"] for c in cells if c["text"])


def page_text(elements: list[dict]) -> str:
    """要素の順に本文を改行でつなぐ。表はセルを（行、列）の順に各1回。"""
    texts = (cell_text(e["table"]) if e.get("table") else e.get("text", "") for e in ordered(elements))
    return "\n".join(t for t in texts if t)


def cer(reference: str, hypothesis: str) -> float | None:
    from rapidfuzz.distance import Levenshtein  # 表示は page_text だけを使うので、ここで読み込む。

    ref, hyp = normalize(reference), normalize(hypothesis)
    return Levenshtein.distance(ref, hyp) / len(ref) if ref else None


def wer(reference: str, hypothesis: str) -> float | None:
    from rapidfuzz.distance import Levenshtein

    ref, hyp = tokenize(reference), tokenize(hypothesis)
    return Levenshtein.distance(ref, hyp) / len(ref) if ref else None


def omission_and_hallucination(reference: str, hypothesis: str) -> tuple[float | None, float | None]:
    ref, hyp = Counter(tokenize(reference)), Counter(tokenize(hypothesis))
    n_ref, n_hyp = sum(ref.values()), sum(hyp.values())
    return (
        sum((ref - hyp).values()) / n_ref if n_ref else None,
        sum((hyp - ref).values()) / n_hyp if n_hyp else None,
    )


def _normalize_value(text: str) -> str:
    """数値と項目は、桁区切りのカンマを除き、負の符号を U+2212（N の後には残らない文字）にそろえて比べる。"""
    # 範囲は、空白が残っているうちに見分け、符号の判定の間だけ区切りを置き換える。
    marked = _SPACE_AT_CJK.sub("", _RANGE.sub("\\1\ue000", _unify(text)))
    return _SIGN.sub("\u2212", _THOUSANDS.sub("", marked)).replace("\ue000", "-")


def numbers_prf(reference: str, hypothesis: str) -> dict:
    ref = Counter(_NUMBER.findall(_normalize_value(reference)))
    hyp = Counter(_NUMBER.findall(_normalize_value(hypothesis)))
    hit, n_ref, n_hyp = sum((ref & hyp).values()), sum(ref.values()), sum(hyp.values())
    return {
        "precision": hit / n_hyp if n_hyp else None,
        "recall": hit / n_ref if n_ref else None,
        "f1": 2 * hit / (n_ref + n_hyp) if n_ref + n_hyp else None,
    }


def _has_value(haystack: str, value: str) -> bool:
    """数字で始まるか終わる値は、数値の途中（隣が数字や小数点に続く数字、直前が負の符号）では一致としない。"""
    if not value:
        return False
    before = "(?<![\\d\u2212])(?<!\\d\\.)" if value[0].isdigit() else ""
    after = r"(?!\d|\.\d)" if value[-1].isdigit() else ""
    return re.search(before + re.escape(value) + after, haystack) is not None


def _same_line_candidates(elements: list[dict]) -> list[str]:
    """要素内の行、表の行、横に並ぶ2要素。"""
    lines, boxed = [], []
    for element in ordered(elements):
        table = element.get("table")
        if table:
            for row in range(table["num_rows"]):
                cells = [c for c in table["cells"] if c["row"] <= row < c["row"] + c["row_span"]]
                lines.append(_normalize_value(" ".join(c["text"] for c in sorted(cells, key=lambda c: c["col"]))))
            continue
        parts = element.get("text", "").strip().splitlines()
        lines += [_normalize_value(line) for line in parts]
        if len(parts) == 1 and element.get("bbox"):  # 複数行の要素は、行ごとにだけ比べる。
            boxed.append((element["bbox"], _normalize_value(parts[0])))
    for i, (a, text_a) in enumerate(boxed):
        for b, text_b in boxed[i + 1 :]:
            if min(a[3], b[3]) - max(a[1], b[1]) >= 0.5 * max(a[3] - a[1], b[3] - b[1]):
                lines.append(f"{text_a}\x00{text_b}")  # 区切りで、2要素にまたがる一致を防ぐ
    return lines


def field_scores(fields: list[dict], elements: list[dict]) -> dict:
    if not fields:
        return {"value_recall": None, "pair_recall": None}
    body = _normalize_value(page_text(elements))
    lines = _same_line_candidates(elements)
    values = pairs = 0
    for field in fields:
        key, value = _normalize_value(field["key"]), _normalize_value(field["value"])
        values += _has_value(body, value)
        pairs += any(key in line and _has_value(line, value) for line in lines)
    return {"value_recall": values / len(fields), "pair_recall": pairs / len(fields)}
