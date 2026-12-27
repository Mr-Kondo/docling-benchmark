"""Notebook の出力が空でコードが文法的に正しいこと（U-27）と、コードの取り直し（U-28）。"""

import json
import subprocess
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
