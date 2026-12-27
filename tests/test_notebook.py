"""Notebook の出力が空で、コードが文法的に正しいこと（U-27）。"""

import json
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
