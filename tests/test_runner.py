"""runner、再開、ミラー、記録（U-16〜U-20）。方式は偽物で、ML は使わない。"""

import fcntl
import itertools
import json
import logging
import pathlib
import shutil
import subprocess
import sys

import pypdfium2
import pytest
from docling_core.types.doc import DocItemLabel, DoclingDocument, Size

from docling_benchmark import cli, runner
from docling_benchmark.config import ConfigError, load_config
from docling_benchmark.pipelines.base import PageOutput


class Fake:
    def __init__(self, name, world):
        self.name, self.world = name, world

    def load(self):
        self.world.calls.append(("load", self.name))
        if self.name in self.world.load_errors:
            raise RuntimeError("no model")

    def warmup(self, path, page_no):
        self.world.calls.append(("warmup", self.name))

    def convert_page(self, path, page_no):
        self.world.calls.append(("convert", self.name, path, page_no))
        action = self.world.actions.get((self.name, page_no))
        if action == "error":
            raise RuntimeError("bad page")
        if action == "crash":
            raise KeyboardInterrupt  # worker ごと落ちる
        text = f"page {page_no}" + (f" {next(self.world.counter)}" if action == "unstable" else "")
        doc = DoclingDocument(name="p")
        doc.add_page(page_no=page_no, size=Size(width=100, height=100))
        doc.add_text(label=DocItemLabel.TEXT, text=text)
        return PageOutput("ok", document=doc, raw=text)

    def describe(self):
        return {"name": self.name, "revision": self.world.revision}


class World:
    def __init__(self):
        self.calls, self.actions, self.load_errors, self.revision = [], {}, set(), "r1"
        self.counter = itertools.count()

    def spawn(self, run_dir, method):
        try:
            return runner.run_worker(run_dir, method, factory=lambda name, config: Fake(name, self))
        except KeyboardInterrupt:
            return -9

    def converted(self, method=None):
        return [(c[1], c[3]) for c in self.calls if c[0] == "convert" and method in (None, c[1])]


@pytest.fixture
def world():
    return World()


@pytest.fixture
def setup(tmp_path):
    (tmp_path / "in").mkdir()
    pdf = pypdfium2.PdfDocument.new()
    pdf.new_page(100, 100)
    pdf.new_page(100, 100)
    pdf.save(tmp_path / "in" / "doc.pdf")
    (tmp_path / "in" / "memo.docx").write_bytes(b"x")
    (tmp_path / "benchmark.yaml").write_text("{}\n", encoding="utf-8")

    def config(*overrides, methods="[docling]"):
        base = [
            f"benchmark.input_dir={tmp_path / 'in'}",
            f"benchmark.output_dir={tmp_path / 'runs'}",
            "benchmark.ground_truth_dir=null",
            f"benchmark.methods={methods}",
        ]
        return load_config(tmp_path / "benchmark.yaml", [*base, *overrides])

    return config


def run_dir_of(tmp_path):
    (run_dir,) = (tmp_path / "runs").iterdir()
    return run_dir


def record(run_dir, method="docling", page=1, rep=1, doc="doc"):
    return json.loads((run_dir / "pages" / method / doc / f"p{page:03d}_r{rep}.json").read_text(encoding="utf-8"))


def test_records_artifacts_repetitions_and_warmup(tmp_path, setup, world):
    world.actions[("docling", 2)] = "unstable"
    config = setup("benchmark.repetitions=2", methods="[granite_v2, docling]")
    assert runner.run(config, spawn=world.spawn) == 0
    run_dir = run_dir_of(tmp_path)
    for method in ("granite_v2", "docling"):
        assert [record(run_dir, method, p, r)["status"] for p in (1, 2) for r in (1, 2)] == ["ok"] * 4
        assert world.converted(method) == [(method, 1), (method, 2), (method, 1), (method, 2)]
    first = record(run_dir)
    assert set(first["artifacts"]) == {
        "raw/docling/doc/p001.json",
        "common/docling/doc/p001.json",
        "export/docling/doc/p001.md",
        "export/docling/doc/p001.html",
    }
    assert first["ram_peak_mb"] > 0 and first["vram"]["allocated_mb"] is None
    assert record(run_dir, page=1, rep=2)["artifacts"] == {}
    assert record(run_dir, page=1, rep=2)["warnings"] == []
    assert record(run_dir, page=2, rep=2)["warnings"] == ["本文が1回目と違います"]
    assert record(run_dir, doc="memo")["status"] == "unsupported"
    assert [c for c in world.calls if c[0] in ("load", "warmup")] == [
        ("load", "granite_v2"),
        ("warmup", "granite_v2"),
        ("load", "docling"),
        ("warmup", "docling"),
    ]
    info = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert info["methods"]["docling"]["describe"] == {"name": "docling", "revision": "r1"}
    assert {"load_s", "warmup_s", "cache_added_bytes"} <= set(info["methods"]["docling"]["loads"][0])
    assert (run_dir / "images" / "doc" / "p002.png").exists()
    assert (run_dir / "pip-freeze.txt").read_text(encoding="utf-8").count("==") > 5


def test_resume_retries_failures_up_to_the_limit(tmp_path, setup, world):
    world.actions[("docling", 2)] = "error"
    assert runner.run(setup(), spawn=world.spawn) == 1
    run_dir = run_dir_of(tmp_path)
    assert record(run_dir, page=2)["errors"] == ["RuntimeError: bad page"]
    world.calls.clear()
    assert runner.run(setup(), run_dir.name, spawn=world.spawn) == 1
    assert world.converted() == [("docling", 2)]
    assert record(run_dir, page=2)["attempts"] == 2
    world.calls.clear()
    assert runner.run(setup(), run_dir.name, spawn=world.spawn) == 1
    assert world.calls == []  # 上限に達したので読み込まない


def test_missing_artifacts_broken_and_running_records_count_as_one_failure(tmp_path, setup, world):
    config = setup("benchmark.repetitions=2")
    assert runner.run(config, spawn=world.spawn) == 0
    run_dir = run_dir_of(tmp_path)
    (run_dir / "common" / "docling" / "doc" / "p001.json").unlink()
    (run_dir / "pages" / "docling" / "doc" / "p002_r1.json").write_text("{", encoding="utf-8")
    running = record(run_dir, page=1, rep=2)
    (run_dir / "pages" / "docling" / "doc" / "p001_r2.json").write_text(
        json.dumps({**running, "status": "running", "attempts": 1}), encoding="utf-8"
    )
    world.calls.clear()
    assert runner.run(config, run_dir.name, spawn=world.spawn) == 0
    assert world.converted() == [("docling", 1), ("docling", 2), ("docling", 1)]
    assert [record(run_dir, page=p, rep=r)["attempts"] for p, r in ((1, 1), (2, 1), (1, 2))] == [2, 2, 2]


def test_changed_artifacts_are_redone_and_given_up_at_the_limit(tmp_path, setup, world):
    assert runner.run(setup(), spawn=world.spawn) == 0
    run_dir = run_dir_of(tmp_path)
    export = run_dir / "export" / "docling" / "doc" / "p001.md"
    export.write_text("changed", encoding="utf-8")
    world.calls.clear()
    assert runner.run(setup(), run_dir.name, spawn=world.spawn) == 0
    assert world.converted() == [("docling", 1)]
    export.write_text("changed", encoding="utf-8")
    world.calls.clear()
    assert runner.run(setup(), run_dir.name, spawn=world.spawn) == 1
    assert world.calls == []
    assert record(run_dir)["status"] == "failed"


@pytest.mark.parametrize(
    ("override", "name"),
    [("granite_v2.dpi=200", "granite_v2"), ("benchmark.page_timeout_s=10", "page_timeout_s")],
)
def test_resume_rejects_changed_settings(tmp_path, setup, world, override, name):
    assert runner.run(setup(), spawn=world.spawn) == 0
    with pytest.raises(ConfigError, match=name):
        runner.run(setup(override), run_dir_of(tmp_path).name, spawn=world.spawn)


@pytest.mark.parametrize("changed", ["source", "gpu"])
def test_resume_rejects_changed_source_or_gpu(tmp_path, setup, world, monkeypatch, changed):
    assert runner.run(setup(), spawn=world.spawn) == 0
    if changed == "source":
        monkeypatch.setattr(runner, "source_hash", lambda: "other")
    else:
        monkeypatch.setattr(runner, "collect_environment", lambda: {"gpu": "Tesla T4", "packages": {}})
    with pytest.raises(ConfigError, match=changed):
        runner.run(setup(), run_dir_of(tmp_path).name, spawn=world.spawn)


def test_changed_input_copy_or_method_description_stops_before_any_page(tmp_path, setup, world):
    world.actions[("docling", 2)] = "error"
    assert runner.run(setup(), spawn=world.spawn) == 1
    run_dir = run_dir_of(tmp_path)
    copy = run_dir / "inputs" / "doc.pdf"
    original = copy.read_bytes()
    copy.write_bytes(original + b" ")
    world.calls.clear()
    assert runner.run(setup(), run_dir.name, spawn=world.spawn) == 2
    assert world.calls == []
    copy.write_bytes(original)
    world.revision = "r2"
    assert runner.run(setup(), run_dir.name, spawn=world.spawn) == 2
    assert world.converted() == []


def test_paths_methods_and_replaced_originals_can_change(tmp_path, setup, world):
    world.actions[("docling", 2)] = "error"
    assert runner.run(setup(), spawn=world.spawn) == 1
    run_dir = run_dir_of(tmp_path)
    (tmp_path / "in" / "doc.pdf").write_bytes(b"replaced")
    world.actions.clear()
    world.calls.clear()
    config = setup(f"benchmark.mirror_dir={tmp_path / 'mirror'}", methods="[docling, granite_v2]")
    assert runner.run(config, run_dir.name, spawn=world.spawn) == 0
    assert world.converted() == [("docling", 2), ("granite_v2", 1), ("granite_v2", 2)]
    assert all(c[2].parent == run_dir / "inputs" for c in world.calls if c[0] == "convert")


def test_double_start_and_unknown_run_id_are_errors(tmp_path, setup, world):
    assert runner.run(setup(), spawn=world.spawn) == 0
    run_dir = run_dir_of(tmp_path)
    with open(run_dir / "lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        with pytest.raises(ConfigError, match="実行中"):
            runner.run(setup(), run_dir.name, spawn=world.spawn)
    with pytest.raises(ConfigError, match="nope"):
        runner.run(setup(), "nope", spawn=world.spawn)


def test_crash_and_failed_load_do_not_stop_other_methods(tmp_path, setup, world):
    world.actions[("granite_v2", 1)] = "crash"
    config = setup(methods="[granite_v2, docling]")
    assert runner.run(config, spawn=world.spawn) == 1
    run_dir = run_dir_of(tmp_path)
    assert record(run_dir, "granite_v2")["status"] == "failed"
    assert "異常終了" in record(run_dir, "granite_v2")["errors"][0]
    assert not (run_dir / "pages" / "granite_v2" / "doc" / "p002_r1.json").exists()
    succeeded = record(run_dir, "docling")
    assert succeeded["status"] == "ok"
    world.load_errors.add("granite_v2")
    assert runner.run(config, run_dir.name, spawn=world.spawn) == 1
    assert record(run_dir, "granite_v2", page=2)["errors"] == ["読込の失敗: RuntimeError: no model"]
    assert record(run_dir, "docling") == succeeded


def test_mirror_copies_artifacts_first_and_restores_a_lost_run(tmp_path, setup, world, monkeypatch):
    copied = []
    copy2 = shutil.copy2
    monkeypatch.setattr(runner.shutil, "copy2", lambda s, d: (copied.append(str(s)), copy2(s, d))[1])
    config = setup(f"benchmark.mirror_dir={tmp_path / 'mirror'}")
    assert runner.run(config, spawn=world.spawn) == 0
    run_dir = run_dir_of(tmp_path)
    first = {name: copied.index(str(run_dir / name)) for name in ("raw/docling/doc/p001.json", "run.json")}
    record_file = str(run_dir / "pages" / "docling" / "doc" / "p001_r1.json")
    assert first["raw/docling/doc/p001.json"] < copied.index(record_file)
    assert not (tmp_path / "mirror" / run_dir.name / "lock").exists()
    shutil.rmtree(run_dir)
    world.calls.clear()
    assert runner.run(config, run_dir.name, spawn=world.spawn) == 0
    assert world.converted() == []


def test_unwritable_mirror_only_warns(tmp_path, setup, world, caplog):
    (tmp_path / "file").write_text("x")
    assert runner.run(setup(f"benchmark.mirror_dir={tmp_path / 'file'}"), spawn=world.spawn) == 0
    assert "ミラーに書けません" in caplog.text


def test_a_failed_mirror_copy_keeps_the_previous_file(tmp_path, monkeypatch):
    run_dir, mirror = tmp_path / "runs" / "r1", tmp_path / "mirror"
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text('{"a": 1}')
    runner._sync(run_dir, mirror)
    (run_dir / "run.json").write_text('{"a": 1, "b": 2}')

    def broken_copy(source, target):
        pathlib.Path(target).write_text('{"a"')  # 途中で切れる
        raise OSError("切断")

    monkeypatch.setattr(runner.shutil, "copy2", broken_copy)
    runner._sync(run_dir, mirror)
    assert json.loads((mirror / "r1" / "run.json").read_text()) == {"a": 1}


def test_run_json_records_conditions_without_secrets(tmp_path, setup, world, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_secret_value")
    assert runner.run(setup(), spawn=world.spawn) == 0
    text = (run_dir_of(tmp_path) / "run.json").read_text(encoding="utf-8")
    info = json.loads(text)
    assert len(info["git"]["commit"]) == 40 and info["source_hash"]
    assert "gpu" in info["environment"] and info["environment"]["packages"]["docling-core"]
    assert len(info["inputs"][0]["sha256"]) == 64 and info["inputs"][0]["warnings"] == []
    assert "hf_secret_value" not in text


def test_worker_processes_record_unsupported_inputs_without_loading(tmp_path, setup):
    (tmp_path / "in" / "doc.pdf").unlink()
    assert runner.run(setup(methods="[granite_v2, docling]")) == 0
    run_dir = run_dir_of(tmp_path)
    for method in ("granite_v2", "docling"):
        assert record(run_dir, method, doc="memo")["status"] == "unsupported"
        assert (run_dir / "logs" / f"{method}.log").is_file()


def test_ground_truth_is_checked_before_the_run_and_evaluated_after(tmp_path, setup, world):
    truth = tmp_path / "gt"
    truth.mkdir()
    (truth / "doc.json").write_text("{", encoding="utf-8")
    with pytest.raises(ConfigError, match="doc.json"):
        runner.run(setup(f"benchmark.ground_truth_dir={truth}"), spawn=world.spawn)
    assert not (tmp_path / "runs").exists()
    element = {"type": "text", "text": "page 1", "bbox": None, "table": None}
    pages = [{"page_no": n, "elements": [element], "fields": []} for n in (1, 2)]
    ground_truth = {"schema_version": 1, "doc_id": "doc", "category": "c", "variant": "digital", "pages": pages}
    (truth / "doc.json").write_text(json.dumps(ground_truth), encoding="utf-8")
    config = setup(f"benchmark.ground_truth_dir={truth}", f"benchmark.mirror_dir={tmp_path / 'mirror'}")
    assert runner.run(config, spawn=world.spawn) == 0
    run_dir = run_dir_of(tmp_path)
    assert (run_dir / "eval" / "pages.csv").is_file()
    assert (tmp_path / "mirror" / run_dir.name / "eval" / "summary.csv").is_file()
    report = tmp_path / "mirror" / run_dir.name / "report" / "report.html"
    assert "B: Docling 標準" in report.read_text(encoding="utf-8")


def test_a_worker_keeps_the_run_locked_after_its_parent_is_gone(tmp_path, setup, world, monkeypatch):
    """親が終わった（落ちた）後も、起動した worker が生きている間は再開を断る。"""
    children, real_popen = [], subprocess.Popen

    class Orphaning:  # worker の代わりに、親より長く生きる子を同じ pass_fds で起動する。
        def __init__(self, pass_fds):
            sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
            children.append(real_popen(sleep, pass_fds=pass_fds))
            self.stdout, self.returncode = iter([]), 0

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def popen(command, *args, **kwargs):
        if "worker" in command:
            return Orphaning(kwargs.get("pass_fds", ()))
        return real_popen(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", popen)
    try:
        runner.run(setup())
        run_dir = run_dir_of(tmp_path)
        with pytest.raises(ConfigError, match="実行中"):
            runner.run(setup(), run_dir.name, spawn=world.spawn)
    finally:
        for child in children:
            child.kill()
            child.wait()
    assert runner.run(setup(), run_dir.name, spawn=world.spawn) == 0


def test_the_report_is_announced_after_it_is_written(tmp_path, setup, world, caplog):
    caplog.set_level(logging.INFO)
    assert runner.run(setup(), spawn=world.spawn) == 0
    report = run_dir_of(tmp_path) / "report" / "report.html"
    assert report.is_file() and f"report: {report}" in caplog.messages


def test_inputs_linked_from_outside_the_run_are_neither_read_nor_mirrored(tmp_path, setup, world):
    assert runner.run(setup(), spawn=world.spawn) == 0
    run_dir = run_dir_of(tmp_path)
    copied, outside = run_dir / "inputs" / "doc.pdf", tmp_path / "outside.pdf"
    outside.write_bytes(copied.read_bytes())
    copied.unlink()
    copied.symlink_to(outside)
    config = setup(f"benchmark.mirror_dir={tmp_path / 'mirror'}")
    assert runner.run(config, run_dir.name, spawn=world.spawn) == 2
    assert not (tmp_path / "mirror" / run_dir.name / "inputs" / "doc.pdf").exists()


def test_restore_does_not_overwrite_a_run_restored_meanwhile(tmp_path):
    run_dir = tmp_path / "runs" / "r1"
    for folder, note in ((tmp_path / "mirror" / "r1", "old"), (run_dir, "new")):
        folder.mkdir(parents=True)
        (folder / "run.json").write_text(json.dumps({"inputs": [], "note": note}))
    runner._restore(tmp_path / "mirror", "r1", run_dir)
    assert json.loads((run_dir / "run.json").read_text())["note"] == "new"
    assert [p.name for p in (tmp_path / "runs").iterdir()] == ["r1"]  # 一時フォルダーを残さない


def test_restore_rejects_symlinks_and_names_that_leave_the_run(tmp_path):
    source, run_dir = tmp_path / "mirror" / "r1", tmp_path / "runs" / "r1"
    source.mkdir(parents=True)
    (source / "run.json").write_text('{"inputs": []}')
    (tmp_path / "secret").write_text("s")
    (source / "link").symlink_to(tmp_path / "secret")
    with pytest.raises(ConfigError, match="シンボリックリンク"):
        runner._restore(tmp_path / "mirror", "r1", run_dir)
    (source / "link").unlink()
    (tmp_path / "mirror" / "r2").symlink_to(source)  # run のフォルダー自体がリンク
    with pytest.raises(ConfigError, match="シンボリックリンク"):
        runner._restore(tmp_path / "mirror", "r2", run_dir.with_name("r2"))
    (source / "run.json").write_text('{"inputs": [{"doc_id": "..", "file": "x.pdf"}]}')
    with pytest.raises(ConfigError, match="名前"):
        runner._restore(tmp_path / "mirror", "r1", run_dir)
    assert not run_dir.exists()


def test_cli_exit_code_for_configuration_errors(tmp_path, setup, capsys):
    setup()  # benchmark.yaml と入力を作る
    args = ["run", "--config", str(tmp_path / "benchmark.yaml"), "--input", str(tmp_path / "in")]
    assert cli.main([*args, "--output", str(tmp_path / "runs"), "--run-id", "../x"]) == 2
    assert "run ID" in capsys.readouterr().err
