"""設定（U-01、U-02）。"""

from pathlib import Path

import pytest

from docling_benchmark.config import DEFAULTS, ConfigError, check_run_id, config_hash, load_config

CONFIGS = Path(__file__).resolve().parents[1] / "configs"


def write(folder, name, text):
    (folder / name).write_text(text, encoding="utf-8")
    return folder / name


def test_shipped_configs_are_the_defaults():
    assert load_config(CONFIGS / "benchmark.yaml", []) == DEFAULTS


def test_yaml_and_set_override_the_defaults(tmp_path):
    path = write(tmp_path, "benchmark.yaml", "repetitions: 3\n")
    write(tmp_path, "granite_v2.yaml", "dpi: 200\n")
    config = load_config(path, ["hybrid.rules.overlap.max_iou=0.6", "benchmark.methods=[docling]", "docling.device=cpu"])
    assert config["benchmark"]["repetitions"] == 3
    assert config["granite_v2"]["dpi"] == 200
    assert config["hybrid"]["rules"]["overlap"] == {"enabled": True, "max_iou": 0.6}
    assert config["benchmark"]["methods"] == ["docling"]
    assert config["docling"]["device"] == "cpu"


@pytest.mark.parametrize(
    "override",
    [
        "benchmark.repetition=3",
        "typo.dpi=1",
        "hybrid.rules.overlap.max_ioa=0.6",
        "benchmark.methods=[docling, granite]",
        "benchmark.methods=[]",
        "benchmark.repetitions=two",
        "benchmark.warmup=1",
        "benchmark.repetitions=0",
        "benchmark.max_attempts=0",
        "granite_v2.dpi=0",
        "granite_v2.dtype=float8",
        "granite_v2.fine_route=1",
        "granite_v2.fine_route=fine",
        "granite_v2.dpi",
        "dpi=200",
        "granite_v2.revisions.500m=main",
        "docling.layout_revision=main",
        "granite_v2.max_new_tokens=0",
        "docling.ocr_languages=[42]",
        "docling.ocr_languages=[]",
        "hybrid.rules.garbled_text.max_ratio=.nan",
        "hybrid.rules.sparse_text.max_chars=-1",
        "hybrid.rules.overlap.max_iou=1.1",
        "hybrid.rules.low_confidence.min_mean_score=1.5",
    ],
)
def test_unknown_keys_names_and_wrong_types_are_errors(tmp_path, override):
    path = write(tmp_path, "benchmark.yaml", "{}\n")
    with pytest.raises(ConfigError):
        load_config(path, [override])


def test_a_huge_integer_is_checked_without_converting_it_to_float(tmp_path):
    path = write(tmp_path, "benchmark.yaml", "{}\n")
    digits = "9" * 320
    assert load_config(path, [f"benchmark.repetitions={digits}"])["benchmark"]["repetitions"] == int(digits)


@pytest.mark.parametrize(("text", "value"), [("true", True), ("false", False), ("auto", "auto")])
def test_fine_route_accepts_auto_or_a_boolean(tmp_path, text, value):
    path = write(tmp_path, "benchmark.yaml", "{}\n")
    assert load_config(path, [f"granite_v2.fine_route={text}"])["granite_v2"]["fine_route"] == value


def test_unknown_key_in_a_yaml_file_is_an_error(tmp_path):
    path = write(tmp_path, "benchmark.yaml", "repetitons: 2\n")
    with pytest.raises(ConfigError, match="repetitons"):
        load_config(path, [])


def test_missing_config_file_is_an_error(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "benchmark.yaml", [])


@pytest.mark.parametrize("run_id", ["20261227-1200", "a.b_c-1"])
def test_usable_run_ids(run_id):
    check_run_id(run_id)


@pytest.mark.parametrize("run_id", ["", ".hidden", "a/b", "..", "日本", "a b"])
def test_unusable_run_ids(run_id):
    with pytest.raises(ConfigError):
        check_run_id(run_id)


def test_config_hash_follows_the_content(tmp_path):
    path = write(tmp_path, "benchmark.yaml", "{}\n")
    base = load_config(path, [])
    assert config_hash(base) == config_hash(load_config(path, []))
    assert config_hash(base) != config_hash(load_config(path, ["granite_v2.dpi=200"]))
