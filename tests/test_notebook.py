"""Notebook の出力が空でコードが文法的に正しいこと（U-27）と、コードの取り直し（U-28）。"""

import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

NOTEBOOKS = sorted((Path(__file__).resolve().parents[1] / "notebooks").glob("*.ipynb"))


def test_there_is_a_notebook():
    assert NOTEBOOKS


@pytest.mark.parametrize("path", NOTEBOOKS, ids=lambda p: p.name)
def test_outputs_are_empty_and_code_compiles(path):
    cells = json.loads(path.read_text(encoding="utf-8"))["cells"]
    code = [cell for cell in cells if cell["cell_type"] == "code"]
    assert code
    for cell in code:
        assert cell["outputs"] == [] and cell["execution_count"] is None
        source = "".join(cell["source"])
        # シェルの行（!）は Python として解釈しない。
        python = "\n".join("" if line.lstrip().startswith("!") else line for line in source.splitlines())
        compile(python, path.name, "exec")


def test_a_replaced_bundle_updates_the_code(tmp_path, monkeypatch):
    """U-28: bundle を差し替えて取得のセルを実行し直すと、新しいコードになる。"""
    cells = json.loads(NOTEBOOKS[0].read_text(encoding="utf-8"))["cells"]
    cell = next(s for c in cells if c["cell_type"] == "code" and "BUNDLE" in (s := "".join(c["source"])))
    repo, work, bundle = tmp_path / "repo", tmp_path / "work", tmp_path / "code.bundle"
    cell = cell.replace('"/content/docling-benchmark"', repr(str(work)))
    cell = cell.replace('"/content/docling-benchmark.bundle"', repr(str(bundle)))
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.chdir(tmp_path)  # セルは作業フォルダーを移すので、後で戻す
    for text in ("v1", "v2"):
        (repo / "code.txt").write_text(text, encoding="utf-8")
        git = ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid"]
        subprocess.run([*git, "add", "code.txt"], check=True)
        subprocess.run([*git, "commit", "-q", "-m", text], check=True)
        subprocess.run([*git, "bundle", "create", "-q", str(bundle), "HEAD", "--branches"], check=True)
        exec(cell, {})
        assert (work / "code.txt").read_text(encoding="utf-8") == text


def cell_with(marker):
    cells = json.loads(NOTEBOOKS[0].read_text(encoding="utf-8"))["cells"]
    return next(s for c in cells if c["cell_type"] == "code" and marker in (s := "".join(c["source"])))


def test_the_token_is_only_sent_to_the_requested_repository(tmp_path, monkeypatch):
    """U-29: 別の origin を持つ作業フォルダーでも、トークンは指定のリポジトリにだけ渡す。"""
    work = tmp_path / "work"
    (work / ".git").mkdir(parents=True)
    origin, sent_to = ["https://git.example.invalid/other.git"], []

    def fake_run(command, env=None, **_):
        if "set-url" in command:
            origin[0] = command[-1]
        if env and "GITHUB_TOKEN" in env and {"clone", "fetch"} & set(command):
            sent_to.append(origin[0])
        return subprocess.CompletedProcess(command, 0, f"{origin[0]}\n" if "get-url" in command else "", "")

    colab = types.ModuleType("google.colab")
    colab.userdata = types.SimpleNamespace(get=lambda name: "dummy-value")
    google = types.ModuleType("google")
    google.colab = colab
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.colab", colab)
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.chdir(tmp_path)
    cell = cell_with("BUNDLE").replace('"/content/docling-benchmark"', repr(str(work)))
    cell = cell.replace('"/content/docling-benchmark.bundle"', repr(str(tmp_path / "none.bundle")))
    cell = cell.replace('"/content/askpass.sh"', repr(str(tmp_path / "askpass.sh")))
    names = {"REPO": "Mr-Kondo/docling-benchmark", "REF": "main"}
    exec(cell, names)
    assert sent_to and set(sent_to) == {"https://x-access-token@github.com/Mr-Kondo/docling-benchmark.git"}
    assert "env" not in names  # トークン入りの環境は、カーネルに残さない


def test_a_failed_setup_stops_the_notebook():
    lines = cell_with("setup_colab.sh").splitlines()
    cell = "\n".join("_exit_code = 1" if line.startswith("!") else line for line in lines)
    with pytest.raises(AssertionError):
        exec(cell, {})


@pytest.mark.parametrize(("code", "stops"), [(0, False), (1, False), (2, True)])
def test_the_run_cell_stops_unless_this_run_made_a_report(tmp_path, monkeypatch, code, stops):
    work = tmp_path / "work"
    run_dir = work / "feedback" / "runs" / "r1"
    (run_dir / "report").mkdir(parents=True)
    (run_dir / "report" / "report.html").write_text("")
    (run_dir / "report.html").write_text("")
    lines = ["2026-12-27 10:00:00,000 INFO run: feedback/runs/r1\n"]
    if not stops:
        lines.append("2026-12-27 10:00:01,000 INFO docling x run: y p1 r1: ok 1.0s\n")  # 文書名に run: がある

    class Process:
        def __init__(self, *args, **kwargs):
            self.stdout, self.returncode = iter(lines), code

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(subprocess, "Popen", Process)
    names = {
        "subprocess": subprocess, "WORK": work, "METHODS": "docling", "input_dir": "in", "gt_dir": "",
        "MODEL_SIZE": "500m", "DPI": 144, "OCR_LANGUAGES": "ja,en", "REPETITIONS": 1, "RUN_ID": "r1", "mirror": None,
    }
    if stops:
        with pytest.raises(AssertionError):
            exec(cell_with("run_benchmark.py"), names)
    else:
        exec(cell_with("run_benchmark.py"), names)
        assert names["RUN_DIR"] == run_dir
