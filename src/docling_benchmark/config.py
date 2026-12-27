"""YAML の読込、--set の上書き、検査、ハッシュ。"""

import copy
import hashlib
import json
import math
import re
from pathlib import Path

import yaml

METHODS = ("granite_v2", "docling", "hybrid")

# 使えるキーと初期値。configs/*.yaml は同じ値を持つ。
DEFAULTS = {
    "benchmark": {
        "methods": list(METHODS),
        "input_dir": "data/eval",
        "ground_truth_dir": "data/eval/gt",
        "output_dir": "feedback/runs",
        "mirror_dir": None,
        "repetitions": 1,
        "warmup": True,
        "max_attempts": 2,
        "page_timeout_s": 900,
    },
    "granite_v2": {
        "model_size": "500m",
        "revisions": {
            "500m": "5c755096c2bda47ca448794fb842f758dd959a58",
            "2b": "1188de9c73d1944d15bbd03ea8691fffe9d1ac09",
        },
        "dtype": "auto",
        "device": "auto",
        "dpi": 144,
        "fine_route": "auto",
        "max_new_tokens": None,
    },
    "docling": {
        "ocr_engine": "easyocr",
        "ocr_languages": ["ja", "en"],
        "ocr_model_dir": None,
        "force_full_page_ocr": False,
        "table_mode": "accurate",
        "layout_revision": "8f39ad3c0b4c58e9c2d2c84a38465abf757272d8",
        "tableformer_commit": "fc0f2d45e2218ea24bce5045f58a389aed16dc23",
        "device": "auto",
    },
    "hybrid": {
        "rules": {
            "b_failed": {"enabled": True},
            "sparse_text": {"enabled": True, "max_chars": 20, "min_ink_ratio": 0.01},
            "garbled_text": {"enabled": True, "max_ratio": 0.02},
            "table_inconsistent": {"enabled": True, "max_empty_cell_ratio": 0.5},
            "overlap": {"enabled": True, "max_iou": 0.5},
            "low_confidence": {"enabled": True, "min_mean_score": 0.8},
            "no_text_layer": {"enabled": True},
        },
        "blank": {"max_ink_ratio": 0.0005},
        "accept": {
            "min_char_ratio": 0.5,
            "max_garbled_ratio": 0.02,
            "repeat": {"max_unit": 50, "min_repeats": 10, "min_chars": 100},
        },
    },
}

# 初期値が None のキーの型と、選べる値。
_NULLABLE = {
    "benchmark.ground_truth_dir": str,
    "benchmark.mirror_dir": str,
    "granite_v2.max_new_tokens": int,
    "docling.ocr_model_dir": str,
}
# 2つの型を取るキー。
_UNIONS = {"granite_v2.fine_route": (str, bool)}
_CHOICES = {
    "granite_v2.fine_route": ("auto", True, False),
    "benchmark.methods": METHODS,
    "granite_v2.model_size": ("500m", "2b"),
    "granite_v2.dtype": ("auto", "float16", "float32", "bfloat16"),
    "granite_v2.device": ("auto", "cpu", "cuda", "mps"),
    "docling.device": ("auto", "cpu", "cuda", "mps"),
    "docling.ocr_engine": ("easyocr", "tesseract"),
    "docling.table_mode": ("accurate", "fast"),
}
# 0以下だと、何も処理せずに成功したように見える。
_POSITIVE = (
    "benchmark.repetitions",
    "benchmark.max_attempts",
    "benchmark.page_timeout_s",
    "granite_v2.dpi",
    "granite_v2.max_new_tokens",
)
# 割合と確信度。1 を超えると、規則が発火しない。
_UNIT = (
    "hybrid.rules.sparse_text.min_ink_ratio",
    "hybrid.rules.garbled_text.max_ratio",
    "hybrid.rules.table_inconsistent.max_empty_cell_ratio",
    "hybrid.rules.overlap.max_iou",
    "hybrid.rules.low_confidence.min_mean_score",
    "hybrid.blank.max_ink_ratio",
    "hybrid.accept.max_garbled_ratio",
)
# 可変の参照（main やタグ）だと、再開の途中で重みが変わり得る。
_COMMITS = (
    "granite_v2.revisions.500m",
    "granite_v2.revisions.2b",
    "docling.layout_revision",
    "docling.tableformer_commit",
)
_RUN_ID = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*")


class ConfigError(Exception):
    """設定、入力、正解の誤り（終了コード2）。"""


def check_run_id(run_id: str) -> None:
    if not _RUN_ID.fullmatch(run_id):
        raise ConfigError(f"run ID に使えない文字があります（英数字と ._- だけ、. で始めない）: {run_id!r}")


def _checked(value, default, key: str):
    """値の型と選択肢を確かめ、入れ子の辞書は初期値に重ねる。"""
    if isinstance(default, dict):
        if not isinstance(value, dict):
            raise ConfigError(f"{key} は辞書で指定してください: {value!r}")
        merged = copy.deepcopy(default)
        for name, item in value.items():
            if name not in default:
                raise ConfigError(f"未知のキーです: {key}.{name}")
            merged[name] = _checked(item, default[name], f"{key}.{name}")
        return merged
    if key in _NULLABLE:
        ok = value is None or (isinstance(value, _NULLABLE[key]) and not isinstance(value, bool))
    elif key in _UNIONS:
        ok = isinstance(value, _UNIONS[key])
    elif isinstance(default, bool):
        ok = isinstance(value, bool)
    elif isinstance(default, (int, float)):
        ok = isinstance(value, (int, float) if isinstance(default, float) else int) and not isinstance(value, bool)
        ok = ok and 0 <= value < math.inf  # NaN は比較が常に偽になり、規則が発火しない。
    elif isinstance(default, list):
        # 空だと、何も測らずに成功したように見える。
        ok = isinstance(value, list) and bool(value) and all(isinstance(v, str) and v for v in value)
    else:
        ok = isinstance(value, type(default))
    if ok and key in _CHOICES:
        ok = all(v in _CHOICES[key] for v in (value if isinstance(value, list) else [value]))
    if ok and key in _POSITIVE:
        ok = value is None or value > 0
    if ok and key in _UNIT:
        ok = value <= 1
    if ok and key in _COMMITS:
        ok = bool(re.fullmatch(r"[0-9a-f]{40}", value))
    if not ok:
        raise ConfigError(f"{key} の値が不正です: {value!r}")
    return value


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConfigError(f"設定を読めません: {path}: {exc}") from exc
    return data or {}


def _as_nested(override: str) -> tuple[str, dict]:
    """`区分.キー=値` を、区分と入れ子の辞書にする。値は YAML として読む。"""
    name, sep, text = override.partition("=")
    keys = name.split(".")
    if not sep or len(keys) < 2 or keys[0] not in DEFAULTS:
        raise ConfigError(f"--set は 区分.キー=値 で指定してください: {override!r}")
    try:
        value = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"--set の値を読めません: {override!r}") from exc
    for key in reversed(keys[1:]):
        value = {key: value}
    return keys[0], value


def load_config(path: Path, overrides: list[str]) -> dict:
    """path を benchmark 区分、同じフォルダーの granite_v2/docling/hybrid.yaml を各区分にする。"""
    path = Path(path)
    config = {}
    for section, default in DEFAULTS.items():
        source = path if section == "benchmark" else path.with_name(f"{section}.yaml")
        data = _read_yaml(source) if section == "benchmark" or source.exists() else {}
        config[section] = _checked(data, default, section)
    for override in overrides:
        section, value = _as_nested(override)
        config[section] = _checked(value, config[section], section)
    return config


def config_hash(config: dict) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
