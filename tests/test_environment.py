"""環境の情報と計測（U-20 の一部）。"""

import subprocess
import sys
import time

from docling_benchmark.environment import (
    MemorySampler,
    collect_environment,
    dtype_for,
    git_info,
    source_hash,
)


def test_environment_has_versions_and_no_environment_variables(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "secret-value-123")
    info = collect_environment()
    assert info["packages"]["docling-core"]
    assert info["python"].startswith("3.13")
    assert "gpu" in info
    assert "secret-value-123" not in repr(info)


def test_git_info_is_empty_outside_a_repository(tmp_path):
    assert git_info(tmp_path) == {"commit": None, "dirty": None}


def test_git_info_of_this_repository():
    info = git_info()
    assert len(info["commit"]) == 40 and isinstance(info["dirty"], bool)


def test_source_hash_is_stable():
    assert source_hash() == source_hash()


def test_explicit_dtype_is_kept_and_cpu_auto_is_float32():
    assert dtype_for("float16", "cuda") == "float16"
    assert dtype_for("auto", "cpu") == "float32"
    assert dtype_for("auto", "mps") == "float32"


def test_memory_sampler_records_the_peak():
    with MemorySampler(interval_s=0.01) as sampler:
        time.sleep(0.05)
    assert sampler.peak_rss_mb > 0


def test_parent_side_functions_do_not_import_torch():
    code = (
        "import sys\n"
        "from docling_benchmark import environment as e\n"
        "e.collect_environment(); e.source_hash(); e.dtype_for('auto', 'cpu')\n"
        "print('torch' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
