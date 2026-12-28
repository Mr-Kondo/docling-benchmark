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
RUN = subprocess.run  # 偽の git を入れる前の本物（askpass の実行に使う）
# ネットワークに出る git に毎回付ける引数（認証情報の補助、問いの文の設定、redirect、URL の書き換えを止める）。
NET = [
    "-c", "credential.helper=", "-c", "credential.useHttpPath=false", "-c", f"http.{URL}.followRedirects=false",
    "-c", f"url.{URL}.insteadOf={URL}",  # 最長一致の置き換えは、ほかの url.*.insteadOf より優先する
]
NEEDS_AUTH = "fatal: could not read Password for 'https://x-access-token@github.com': terminal prompts disabled\n"


class SecretNotFoundError(Exception):
    """偽の google.colab.userdata の例外。"""


def fetch_cell(
    tmp_path, monkeypatch, *, origin, rewrite=None, fail_on=None, envs=None, calls=None, probe=NEEDS_AUTH,
    secret_error=None, rewrite_only_in_work=False,
):
    """取得のセルを、偽の git と Secret で実行する準備。(セル, 名前空間, トークンを送った先) を返す。"""
    work = tmp_path / "work"
    if origin is not None:
        (work / ".git").mkdir(parents=True)
    current, sent_to = [origin], []

    def fake_run(command, env=None, **_):
        if env is not None and envs is not None:
            envs.append(env)
        if calls is not None:
            calls.append((command, dict(env or {})))
        if "ls-remote" in command and "--get-url" not in command:  # 認証なしで読めるかの確認（probe が失敗の出力）
            return subprocess.CompletedProcess(command, 128 if probe else 0, "", probe or "")
        if "set-url" in command:
            current[0] = command[-1]
        rewritten = rewrite and (not rewrite_only_in_work or "-C" in command)  # 作業フォルダーだけの設定
        out = current[0] if "remote.origin.url" in command else ""  # config --get は、書き換える前の URL
        if "get-url" in command or "--get-url" in command:  # get-url は、git の設定で書き換えた後の URL を返す
            target = command[-1] if "--get-url" in command and command[-1] != "origin" else current[0]
            out = rewrite if rewritten else target
        if env and "GITHUB_TOKEN" in env and {"clone", "fetch"} & set(command):
            sent_to.append(command[command.index("clone") + 1] if "clone" in command else current[0])
        if "clone" in command:
            (work / ".git").mkdir(parents=True, exist_ok=True)
            current[0] = command[command.index("clone") + 1]
        return subprocess.CompletedProcess(command, 128 if fail_on in command else 0, f"{out}\n", "")

    def get_secret(name):
        if secret_error:
            raise secret_error(name)
        return "dummy-value"

    colab = types.ModuleType("google.colab")
    colab.userdata = types.SimpleNamespace(get=get_secret)
    google = types.ModuleType("google")
    google.colab = colab
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.colab", colab)
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.chdir(tmp_path)
    cell = cell_with("BUNDLE").replace('"/content/docling-benchmark"', repr(str(work)))
    cell = cell.replace('"/content/docling-benchmark.bundle"', repr(str(tmp_path / "none.bundle")))
    cell = cell.replace('"/content/askpass.sh"', repr(str(tmp_path / "askpass.sh")))
    return cell, {"REPO": "Mr-Kondo/docling-benchmark", "REF": "some-ref"}, sent_to


@pytest.mark.parametrize("origin", [None, "https://user:s3cret@git.example.invalid/other.git"])
def test_the_token_is_only_sent_to_the_requested_repository(tmp_path, monkeypatch, capsys, origin):
    """U-29: 別の origin を持つ作業フォルダーでも、トークンは指定のリポジトリにだけ渡す。"""
    calls = []
    cell, names, sent_to = fetch_cell(tmp_path, monkeypatch, origin=origin, calls=calls)
    exec(cell, names)
    assert sent_to and set(sent_to) == {URL}
    with_token = [env for _, env in calls if "GITHUB_TOKEN" in env]
    assert with_token and all(env["GIT_ASKPASS"] == str(tmp_path / "askpass.sh") for env in with_token)
    # トレースの記録は、環境変数の値（token）を出力することがある。
    off = {"GIT_TRACE2": "0", "GIT_TRACE2_PERF": "0", "GIT_TRACE2_EVENT": "0", "GIT_TRACE_REDACT": "1"}
    assert all(off.items() <= env.items() for env in with_token)
    assert "env" not in names  # トークン入りの環境は、カーネルに残さない
    assert "s3cret" not in capsys.readouterr().out  # 上書き前の URL は表示しない


@pytest.mark.parametrize(
    ("origin", "rewrite", "in_work_only"),
    [
        (None, "https://mirror.example.invalid/x.git", False),
        ("https://github.com/other/repo.git", "https://mirror.example.invalid/x.git", False),
        ("https://github.com/other/repo.git", "https://mirror.example.invalid/x.git", True),
        ("https://github.com/other/repo.git", "git@github.com:other/repo.git", False),  # SSH への書き換え
    ],
    ids=["new", "existing", "work-folder-config", "ssh"],
)
def test_the_token_is_not_sent_when_git_rewrites_the_url(tmp_path, monkeypatch, origin, rewrite, in_work_only):
    cell, names, sent_to = fetch_cell(
        tmp_path, monkeypatch, origin=origin, rewrite=rewrite, rewrite_only_in_work=in_work_only,
        secret_error=AssertionError,
    )
    with pytest.raises(AssertionError, match="insteadOf"):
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


@pytest.mark.parametrize("origin", [None, "https://github.com/other/repo.git"])
def test_a_public_repository_is_fetched_without_the_secret(tmp_path, monkeypatch, origin):
    """U-33: 認証なしで読めるリポジトリは、Secret を読まず、認証情報を引き継がずに取る。"""
    monkeypatch.setenv("GITHUB_TOKEN", "inherited")
    monkeypatch.setenv("GIT_ASKPASS", "/inherited/askpass.sh")
    calls = []
    cell, names, sent_to = fetch_cell(
        tmp_path, monkeypatch, origin=origin, probe=None, calls=calls, secret_error=AssertionError
    )
    exec(cell, names)
    work = str(tmp_path / "work")
    clone = [[*NET, "clone", URL, work]] if origin is None else []
    where = [] if origin is None else ["-C", work]  # 書き換えの事前検査と通信は、同じ設定を読むフォルダーで行う
    assert [*where, "ls-remote", "--get-url", URL] in [command[1:] for command, _ in calls]
    assert [command[1:] for command, env in calls if env] == [
        [*where, *NET, "ls-remote", URL, "HEAD"],
        *clone,
        ["-C", work, *NET, "fetch", "--no-recurse-submodules", "origin", "some-ref"],  # 子の git に token を渡さない
    ]
    for _, env in calls:
        if env:
            assert env["GIT_ASKPASS"] == "" and env["GIT_TERMINAL_PROMPT"] == "0" and "GITHUB_TOKEN" not in env
    assert sent_to == [] and not (tmp_path / "askpass.sh").exists()


@pytest.mark.parametrize(
    "error",
    [
        "fatal: unable to access 'https://github.com/': Could not resolve host: github.com\n",
        "fatal: could not read Password for 'http://user@proxy.example.invalid:8080': terminal prompts disabled\n",
        f"remote: {NEEDS_AUTH}fatal: unable to access 'https://github.com/': The requested URL returned error: 500\n",
    ],
    ids=["network", "proxy", "server-text"],
)
def test_a_failure_other_than_github_authentication_does_not_read_the_secret(tmp_path, monkeypatch, capsys, error):
    """U-33: GitHub の認証が要る場合を除く失敗（通信、プロキシ、応答本文など）では、Secret を読まずに止まる。"""
    cell, names, sent_to = fetch_cell(tmp_path, monkeypatch, origin=None, probe=error, secret_error=AssertionError)
    with pytest.raises(subprocess.CalledProcessError):
        exec(cell, names)
    assert sent_to == []
    assert error.strip() in capsys.readouterr().out


@pytest.mark.parametrize("ref", ["--recurse-submodules=yes", "main\0", "main\n"], ids=["option", "nul", "newline"])
def test_a_ref_that_git_would_not_read_as_a_ref_stops_before_the_secret(tmp_path, monkeypatch, ref):
    """U-35: オプションに見える REF や制御文字を含む REF は、通信する git と Secret の取得より前に止まる。"""
    calls = []
    cell, names, sent_to = fetch_cell(tmp_path, monkeypatch, origin=None, calls=calls, secret_error=AssertionError)
    names["REF"] = ref
    with pytest.raises(AssertionError, match="REF"):
        exec(cell, names)
    assert sent_to == [] and calls == []


def test_a_private_repository_without_the_secret_stops_with_the_secret_error(tmp_path, monkeypatch, capsys):
    cell, names, sent_to = fetch_cell(tmp_path, monkeypatch, origin=None, secret_error=SecretNotFoundError)
    with pytest.raises(SecretNotFoundError):
        exec(cell, names)
    assert sent_to == []
    assert "認証なしでは読めません" in capsys.readouterr().out


def test_the_askpass_answers_only_the_github_password_prompt(tmp_path, monkeypatch):
    """U-34: askpass は、github.com の password の問いにだけ token を返す（プロキシや別のホストには返さない）。"""
    cell, names, _ = fetch_cell(tmp_path, monkeypatch, origin=None)
    exec(cell, names)

    def answer(prompt):
        script = str(tmp_path / "askpass.sh")
        return RUN([script, prompt], env={"GITHUB_TOKEN": "dummy-value"}, capture_output=True, text=True).stdout

    assert answer("Password for 'https://x-access-token@github.com': ") == "dummy-value\n"
    assert answer("Password for 'http://user@proxy.example.invalid:8080': ") == ""
    assert answer("Password for 'https://x-access-token@github.com.example.invalid': ") == ""


def test_the_secret_is_read_only_after_the_askpass_is_ready(tmp_path, monkeypatch):
    """U-34: askpass の準備に失敗しても、例外の trace に token が残らないよう、Secret は最後に読む。"""
    cell, names, _ = fetch_cell(tmp_path, monkeypatch, origin=None, secret_error=AssertionError)
    cell = cell.replace(repr(str(tmp_path / "askpass.sh")), repr(str(tmp_path / "missing" / "askpass.sh")))
    with pytest.raises(FileNotFoundError):
        exec(cell, names)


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
