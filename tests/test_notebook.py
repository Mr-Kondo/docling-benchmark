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


URL = "https://x-access-token@github.com/Mr-Kondo/docling-benchmark.git"


def fetch_cell(tmp_path, monkeypatch, *, origin, rewrite=None, fail_on=None, envs=None):
    """取得のセルを、偽の git と Secret で実行する準備。(セル, 名前空間, トークンを送った先) を返す。"""
    work = tmp_path / "work"
    if origin is not None:
        (work / ".git").mkdir(parents=True)
    current, sent_to = [origin], []

    def fake_run(command, env=None, **_):
        if env is not None and envs is not None:
            envs.append(env)
        if "set-url" in command:
            current[0] = command[-1]
        out = current[0] if "get-url" in command else ""
        if "--get-url" in command:  # ls-remote --get-url は、git の設定で書き換えた後の URL を返す
            out = rewrite or (current[0] if command[-1] == "origin" else command[-1])
        if env and "GITHUB_TOKEN" in env and {"clone", "fetch"} & set(command):
            sent_to.append(command[command.index("clone") + 1] if "clone" in command else current[0])
        if "clone" in command:
            (work / ".git").mkdir(parents=True, exist_ok=True)
            current[0] = command[command.index("clone") + 1]
        return subprocess.CompletedProcess(command, 128 if fail_on in command else 0, f"{out}\n", "")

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
    return cell, {"REPO": "Mr-Kondo/docling-benchmark", "REF": "main"}, sent_to


@pytest.mark.parametrize("origin", [None, "https://user:s3cret@git.example.invalid/other.git"])
def test_the_token_is_only_sent_to_the_requested_repository(tmp_path, monkeypatch, capsys, origin):
    """U-29: 別の origin を持つ作業フォルダーでも、トークンは指定のリポジトリにだけ渡す。"""
    cell, names, sent_to = fetch_cell(tmp_path, monkeypatch, origin=origin)
    exec(cell, names)
    assert sent_to and set(sent_to) == {URL}
    assert "env" not in names  # トークン入りの環境は、カーネルに残さない
    assert "s3cret" not in capsys.readouterr().out  # 上書き前の URL は表示しない


@pytest.mark.parametrize("origin", [None, "https://github.com/other/repo.git"])
def test_the_token_is_not_sent_when_git_rewrites_the_url(tmp_path, monkeypatch, origin):
    rewrite = "https://mirror.example.invalid/x.git"
    cell, names, sent_to = fetch_cell(tmp_path, monkeypatch, origin=origin, rewrite=rewrite)
    with pytest.raises(AssertionError):
        exec(cell, names)
    assert sent_to == []


def test_a_failed_fetch_does_not_leave_the_token_behind(tmp_path, monkeypatch):
    origin, envs = "https://github.com/other/repo.git", []
    cell, names, _ = fetch_cell(tmp_path, monkeypatch, origin=origin, fail_on="fetch", envs=envs)
    with pytest.raises(subprocess.CalledProcessError):
        exec(cell, names)
    assert "env" not in names
    assert envs and all("GITHUB_TOKEN" not in env for env in envs)  # 例外の情報から辞書を辿っても残らない


def test_a_git_that_cannot_start_does_not_leave_the_token_in_the_error(tmp_path, monkeypatch):
    cell, names, _ = fetch_cell(tmp_path, monkeypatch, origin="https://github.com/other/repo.git")
    fake = subprocess.run

    def no_process(command, env=None, **kwargs):
        if "fetch" in command:
            env_list = [f"{key}={value}" for key, value in env.items()]  # subprocess が起動の時に作る写し
            raise OSError(11, f"Resource temporarily unavailable ({len(env_list)})")
        return fake(command, env=env, **kwargs)

    monkeypatch.setattr(subprocess, "run", no_process)
    with pytest.raises(RuntimeError) as failed:
        exec(cell, names)
    seen, error = [], failed.value
    while error:
        trace = error.__traceback__.tb_next  # 先頭は、このテスト自身
        while trace:  # IPython は、例外の trace とその変数を保持する
            seen.append(repr(trace.tb_frame.f_locals))
            trace = trace.tb_next
        error = error.__context__ or error.__cause__
    assert seen and "dummy-value" not in "".join(seen)


def test_a_failed_setup_stops_the_notebook():
    lines = cell_with("setup_colab.sh").splitlines()
    cell = "\n".join("_exit_code = 1" if line.startswith("!") else line for line in lines)
    with pytest.raises(AssertionError):
        exec(cell, {})


@pytest.mark.parametrize(
    ("code", "reported", "stops"), [(0, True, False), (1, True, False), (1, False, True), (2, False, True)]
)
def test_the_run_cell_stops_unless_this_run_made_a_report(tmp_path, monkeypatch, code, reported, stops):
    work = tmp_path / "work"
    run_dir = work / "feedback" / "runs" / "r1"
    (run_dir / "report").mkdir(parents=True)
    (run_dir / "report" / "report.html").write_text("")  # 前の回の報告
    lines = [
        "2026-12-27 10:00:00,000 INFO run: feedback/runs/r1\n",
        "2026-12-27 10:00:01,000 INFO docling x report: y p1 r1: ok 1.0s\n",  # 文書名に report: がある
    ]
    if reported:
        lines.append("2026-12-27 10:00:02,000 INFO report: feedback/runs/r1/report/report.html\n")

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
