"""run の作成と再開、方式ごとの worker の起動、ページの保存、ミラー。

親（run）は run.json と入力の複製を作り、方式ごとに worker（run_worker）を順に起動する。
モデルを読み込むのは worker だけ。ページは、開始の記録、成果物、完了の記録の順に保存する。
"""

import contextlib
import fcntl
import functools
import importlib.metadata
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import ConfigError, check_run_id, config_hash
from .environment import (
    REPO_ROOT,
    MemorySampler,
    collect_environment,
    empty_cache,
    git_info,
    model_cache_bytes,
    reset_vram,
    source_hash,
    synchronize,
    torch_info,
    vram_peak,
)
from .evaluation.aggregate import evaluate_run, load_ground_truth
from .evaluation.text import normalize, page_text
from .inputs import copy_inputs, discover, doc_id_of, image_warnings, render_page
from .pipelines import create
from .pipelines.base import PageOutput, common_of
from .records import artifacts_intact, sha256_of
from .visualization.report import write_report

_log = logging.getLogger(__name__)
_SUCCESS = ("ok", "partial")
# 上限に達した未完了の記録を failed にするときの理由。
_GAVE_UP = {
    "running": "worker の異常終了",
    "ok": "成果物が欠けているか、内容が違います",
    "partial": "成果物が欠けているか、内容が違います",
}


def run(config: dict, run_id: str | None = None, spawn=None) -> int:
    """新しい run を実行する。run_id があれば再開する。終了コードを返す。"""
    settings = config["benchmark"]
    mirror = _mirror_of(config)
    if run_id is None:
        run_dir = _create_run(config, Path(settings["output_dir"]))
    else:
        check_run_id(run_id)
        run_dir = Path(settings["output_dir"]) / run_id
        if not (run_dir / "run.json").is_file():
            _restore(mirror, run_id, run_dir)
    with _locked(run_dir) as lock:
        # worker もロックを受け継ぐので、親だけが止まっても、worker が残る間は再開できない。
        spawn = spawn or functools.partial(_spawn_process, lock_fd=lock.fileno())
        if run_id is not None:
            _update_for_resume(run_dir, config)
            inputs = _read_json(run_dir / "run.json")["inputs"]
            load_ground_truth(settings["ground_truth_dir"], {d["doc_id"]: d["pages"] for d in inputs if d["supported"]})
        _log.info("run: %s", run_dir)
        _sync(run_dir, mirror)
        for method in settings["methods"]:
            code = spawn(run_dir, method)
            if code == 2:
                return 2
            if code != 0:
                _log.error("%s の worker が終了コード %s で終了しました（logs/%s.log）", method, code, method)
                _mark_crashed(run_dir, method, code)
            _sync(run_dir, mirror)
        evaluate_run(run_dir, settings["ground_truth_dir"])
        _log.info("report: %s", write_report(run_dir))  # Notebook は、この行で今回の報告と判断する。
        _sync(run_dir, mirror)
        return _exit_code(run_dir, settings["methods"])


def run_worker(run_dir: Path, method_name: str, factory=create) -> int:
    """1方式の未完了のページを処理する。条件が違えば何も処理せず 2 を返す。"""
    run_dir = Path(run_dir)
    info = _read_json(run_dir / "run.json")
    config = info["config"]
    mirror = _mirror_of(config)
    inputs = run_dir.resolve() / "inputs"
    for doc in info["inputs"]:
        path = run_dir / "inputs" / doc["file"]
        if not (path.resolve().is_relative_to(inputs) and path.is_file() and sha256_of(path) == doc["sha256"]):
            _log.error("入力の複製が開始時と違います: %s", doc["file"])
            return 2
    for doc, page_no in _pages(info, supported=False):
        path = _record_path(run_dir, method_name, doc["doc_id"], page_no, 1)
        if not path.exists():
            _write_json(path, _record(method_name, doc, page_no, 1, "unsupported", 0))
    targets = _targets(run_dir, method_name, info)
    if not targets:
        return 0

    try:
        cache_before = model_cache_bytes()
        started = time.perf_counter()
        method = factory(method_name, config)
        method.load()
        load_s = time.perf_counter() - started
        description = json.loads(json.dumps(method.describe(), default=str))
    except Exception as exc:
        _log.exception("%s: 読込に失敗しました", method_name)
        reason = f"読込の失敗: {type(exc).__name__}: {exc}"
        for doc, page_no, rep, attempts in targets:
            path = _record_path(run_dir, method_name, doc["doc_id"], page_no, rep)
            _write_json(path, _record(method_name, doc, page_no, rep, "failed", attempts, errors=[reason]))
        _sync(run_dir, mirror)
        return 0

    entry = info["methods"].setdefault(method_name, {"describe": None, "loads": []})
    if entry["describe"] is not None and entry["describe"] != description:
        _log.error("%s: describe() が前回と違います: %s → %s", method_name, entry["describe"], description)
        return 2
    entry["describe"] = description
    load = {
        "at": _now(),
        "load_s": load_s,
        "cache_added_bytes": model_cache_bytes() - cache_before,
        "warmup_s": None,
        "torch": torch_info(),
    }
    entry["loads"].append(load)
    _write_json(run_dir / "run.json", info)
    if config["benchmark"]["warmup"]:
        doc, page_no, *_ = targets[0]
        started = time.perf_counter()
        try:
            method.warmup(run_dir / "inputs" / doc["file"], page_no)
            synchronize()
        except Exception as exc:
            _log.exception("%s: 暖機に失敗しました", method_name)
            load["warmup_error"] = f"{type(exc).__name__}: {exc}"
        load["warmup_s"] = time.perf_counter() - started
        _write_json(run_dir / "run.json", info)

    for doc, page_no, rep, attempts in targets:
        _run_page(run_dir, method, method_name, doc, page_no, rep, attempts)
        _sync(run_dir, mirror)
    return 0


def _run_page(run_dir: Path, method, name: str, doc: dict, page_no: int, rep: int, attempts: int) -> None:
    path = _record_path(run_dir, name, doc["doc_id"], page_no, rep)
    started_at = _now()
    _write_json(path, _record(name, doc, page_no, rep, "running", attempts, started_at=started_at))
    reset_vram()
    with MemorySampler() as sampler:
        started = time.perf_counter()
        try:
            output = method.convert_page(run_dir / "inputs" / doc["file"], page_no)
            synchronize()
        except Exception as exc:
            _log.exception("%s: %s p%d の変換に失敗しました", name, doc["doc_id"], page_no)
            output = PageOutput("failed", errors=[f"{type(exc).__name__}: {exc}"])
        seconds = time.perf_counter() - started
    record = _record(
        name,
        doc,
        page_no,
        rep,
        output.status,
        attempts,
        started_at=started_at,
        seconds=seconds,
        ram_peak_mb=sampler.peak_rss_mb,
        vram=vram_peak(),
        warnings=list(output.warnings),
        errors=list(output.errors),
        info=output.info,
    )
    try:
        common = common_of(output, doc["doc_id"], page_no, name)
        if rep == 1:
            stem = f"{name}/{doc['doc_id']}/{_page_name(page_no)}"
            _save_outputs(run_dir, stem, output, common, record["artifacts"])
        elif _differs_from_first(run_dir, name, doc["doc_id"], page_no, common):
            record["warnings"].append("本文が1回目と違います")
    except Exception as exc:
        _log.exception("%s: %s p%d の保存に失敗しました", name, doc["doc_id"], page_no)
        record["status"] = "failed"
        record["errors"].append(f"保存の失敗: {type(exc).__name__}: {exc}")
    if record["status"] == "failed":
        empty_cache()
    _write_json(path, record)
    _log.info("%s %s p%d r%d: %s %.1fs", name, doc["doc_id"], page_no, rep, record["status"], seconds)


def _save_outputs(run_dir: Path, stem: str, output: PageOutput, common: dict | None, artifacts: dict) -> None:
    """原出力、共通形式、エクスポートを書き、artifacts に {相対パス: SHA-256} を足す。"""

    def save(name: str, text: str) -> None:
        artifacts[name] = _write(run_dir / name, text)

    if output.raw is not None:
        raw = output.raw if isinstance(output.raw, str) else json.dumps(output.raw, ensure_ascii=False, default=str)
        save(f"raw/{stem}.{output.raw_ext}", raw)
    if common is not None:
        save(f"common/{stem}.json", json.dumps(common, ensure_ascii=False, indent=1, default=str))
    if output.document is not None:
        save(f"export/{stem}.md", output.document.export_to_markdown())
        save(f"export/{stem}.html", output.document.export_to_html())


def _differs_from_first(run_dir: Path, method: str, doc_id: str, page_no: int, common: dict | None) -> bool:
    first = run_dir / "common" / method / doc_id / f"{_page_name(page_no)}.json"
    if common is None or not first.is_file():
        return False
    return normalize(page_text(common["elements"])) != normalize(page_text(_read_json(first)["elements"]))


def _targets(run_dir: Path, method: str, info: dict) -> list[tuple]:
    """今回処理する (文書, ページ, 反復, 何回目の試行か)。上限に達した未完了は failed にする。"""
    settings = info["config"]["benchmark"]
    targets = []
    for rep in range(1, settings["repetitions"] + 1):
        for doc, page_no in _pages(info):
            path = _record_path(run_dir, method, doc["doc_id"], page_no, rep)
            record = _load_record(path)
            if record is None:
                targets.append((doc, page_no, rep, 1))
                continue
            status = record.get("status")
            stem = f"{method}/{doc['doc_id']}/{_page_name(page_no)}"
            if status == "unsupported" or (status in _SUCCESS and artifacts_intact(run_dir, record, stem, rep)):
                continue
            # 読めない記録も、失敗1回と数える。
            failures = max(record.get("attempts", 1), 1)
            if failures < settings["max_attempts"]:
                targets.append((doc, page_no, rep, failures + 1))
            elif status != "failed":
                errors = [_GAVE_UP.get(status, "記録を読めません")]
                _write_json(path, _record(method, doc, page_no, rep, "failed", failures, errors=errors))
    return targets


def _pages(info: dict, supported: bool = True):
    for doc in info["inputs"]:
        if doc["supported"] == supported:
            for page_no in range(1, doc["pages"] + 1):
                yield doc, page_no


def _page_name(page_no: int) -> str:
    return f"p{page_no:03d}"


def _record_path(run_dir: Path, method: str, doc_id: str, page_no: int, rep: int) -> Path:
    return run_dir / "pages" / method / doc_id / f"{_page_name(page_no)}_r{rep}.json"


def _record(method: str, doc: dict, page_no: int, rep: int, status: str, attempts: int, **extra) -> dict:
    record = {
        "method": method,
        "doc_id": doc["doc_id"],
        "page_no": page_no,
        "repetition": rep,
        "status": status,
        "attempts": attempts,
        "warnings": [],
        "errors": [],
        "artifacts": {},
    }
    return record | extra


def _load_record(path: Path) -> dict | None:
    """記録が無ければ None、読めなければ空の辞書。"""
    if not path.exists():
        return None
    try:
        record = _read_json(path)
        return record if {"status", "attempts"} <= set(record) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _mark_crashed(run_dir: Path, method: str, code: int) -> None:
    for path in sorted((run_dir / "pages" / method).rglob("*.json")):
        record = _load_record(path)
        if record and record["status"] == "running":
            record |= {"status": "failed", "errors": [f"worker の異常終了（終了コード {code}）"]}
            _write_json(path, record)


def _exit_code(run_dir: Path, methods: list[str]) -> int:
    """今回の方式に失敗か未実行のページがあれば 1（unsupported だけなら 0）。"""
    info = _read_json(run_dir / "run.json")
    for method in methods:
        for rep in range(1, info["config"]["benchmark"]["repetitions"] + 1):
            for doc, page_no in _pages(info):
                record = _load_record(_record_path(run_dir, method, doc["doc_id"], page_no, rep))
                if not record or record["status"] not in _SUCCESS:
                    return 1
    return 0


def _create_run(config: dict, output: Path) -> Path:
    docs, unsupported = discover(Path(config["benchmark"]["input_dir"]))
    if not docs and not unsupported:
        raise ConfigError(f"入力がありません: {config['benchmark']['input_dir']}")
    # 正解の誤りは、実行の前に止める。
    load_ground_truth(config["benchmark"]["ground_truth_dir"], {d.doc_id: d.pages for d in docs})
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir, number = output / stamp, 1
    while run_dir.exists():
        number += 1
        run_dir = output / f"{stamp}-{number}"
    run_dir.mkdir()
    docs, unsupported = copy_inputs(docs, unsupported, run_dir / "inputs")
    try:
        for doc in docs:
            for page_no in range(1, doc.pages + 1):
                image = run_dir / "images" / doc.doc_id / f"{_page_name(page_no)}.png"
                image.parent.mkdir(parents=True, exist_ok=True)
                render_page(doc.path, page_no, config["granite_v2"]["dpi"]).save(image)
    except Exception as exc:
        shutil.rmtree(run_dir)
        raise ConfigError(f"ページを画像にできません: {doc.path.name}: {exc}") from exc

    inputs = [
        {"doc_id": d.doc_id, "file": d.path.name, "sha256": d.sha256, "pages": d.pages, "supported": True}
        | {"warnings": image_warnings(d.path)}
        for d in docs
    ]
    inputs += [
        {"doc_id": doc_id_of(p), "file": p.name, "sha256": sha256_of(p), "pages": 1, "supported": False, "warnings": []}
        for p in unsupported
    ]
    for warning in [w for doc in inputs for w in doc["warnings"]]:
        _log.warning(warning)
    packages = sorted({f"{d.metadata['Name']}=={d.version}" for d in importlib.metadata.distributions()}, key=str.lower)
    _write(run_dir / "pip-freeze.txt", "\n".join(packages) + "\n")
    requirements = REPO_ROOT / "requirements-colab.txt"
    _write_json(
        run_dir / "run.json",
        {
            "schema_version": 1,
            "run_id": run_dir.name,
            "created_at": _now(),
            "config": config,
            "config_hash": config_hash(config),
            "inputs": inputs,
            "requirements_sha256": sha256_of(requirements) if requirements.is_file() else None,
            "git": git_info(),
            "source_hash": source_hash(),
            "environment": collect_environment(),
            "methods": {},
        },
    )
    return run_dir


def _conditions(config: dict) -> dict:
    """出力を変える設定（パス、methods、max_attempts は含めない）。"""
    values = {name: config[name] for name in ("granite_v2", "hybrid")}
    values["docling"] = {k: v for k, v in config["docling"].items() if k != "ocr_model_dir"}
    return values | {name: config["benchmark"][name] for name in ("repetitions", "warmup", "page_timeout_s")}


def _gpu_name(environment: dict) -> str:
    return (environment.get("gpu") or "").split(",")[0]


def _update_for_resume(run_dir: Path, config: dict) -> None:
    """条件が違えばエラーにし、同じならパスや methods などの変えてよい設定を記録し直す。"""
    info = _read_json(run_dir / "run.json")
    old, new = _conditions(info["config"]), _conditions(config)
    changed = [name for name in new if old[name] != new[name]]
    environment = collect_environment()
    if info["source_hash"] != source_hash():
        changed.append("source_hash")
    if _gpu_name(info["environment"]) != _gpu_name(environment):
        changed.append("gpu")
    if info["environment"].get("packages") != environment.get("packages"):
        changed.append("packages")
    if changed:
        raise ConfigError(f"再開の条件が開始時と違います: {', '.join(changed)}")
    info["config"], info["config_hash"] = config, config_hash(config)
    _write_json(run_dir / "run.json", info)


def _restore(mirror: Path | None, run_id: str, run_dir: Path) -> None:
    """ミラーの run を戻す。ミラーは外部の保存先なので、リンクと run の外を指す名前は拒む。"""
    source = mirror / run_id if mirror else None
    if source is None or not (source / "run.json").is_file():
        raise ConfigError(f"run がありません（手元にもミラーにも無い）: {run_id}")
    if source.is_symlink() or any(path.is_symlink() for path in source.rglob("*")):
        raise ConfigError(f"ミラーの run にシンボリックリンクがあります: {source}")
    names = [name for doc in _read_json(source / "run.json")["inputs"] for name in (doc["doc_id"], doc["file"])]
    if any(name == ".." or name != Path(name).name for name in names):
        raise ConfigError(f"ミラーの run.json に、run の外を指す名前があります: {source}")
    _log.info("ミラーから戻します: %s", source)
    # 別の場所に写してから改名する。同時の再開が先に戻していれば、そちらを使う。
    temporary = run_dir.with_name(f".{run_id}.{os.getpid()}.restoring")
    shutil.copytree(source, temporary)
    try:
        temporary.rename(run_dir)
    except OSError:
        shutil.rmtree(temporary)


def _mirror_of(config: dict) -> Path | None:
    mirror = config["benchmark"]["mirror_dir"]
    return Path(mirror) if mirror else None


def _sync(run_dir: Path, mirror: Path | None) -> None:
    """新しいか変わったファイルを、成果物、記録の順にミラーへ写す。失敗は警告にとどめる。"""
    if mirror is None:
        return
    target_root = mirror / run_dir.name

    def is_record(path: Path) -> bool:
        relative = path.relative_to(run_dir)
        return relative.parts[0] == "pages" or relative.name == "run.json"

    root = run_dir.resolve()  # run の外を指すリンクは、ミラーに写さない。
    files = [
        p
        for p in run_dir.rglob("*")
        if p.is_file() and p.name != "lock" and p.suffix != ".tmp" and p.resolve().is_relative_to(root)
    ]
    try:
        for path in sorted(files, key=lambda p: (is_record(p), p)):
            target = target_root / path.relative_to(run_dir)
            source = path.stat()
            if target.is_file():
                copied = target.stat()
                if copied.st_size == source.st_size and copied.st_mtime_ns >= source.st_mtime_ns:
                    continue
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(target.name + ".tmp")  # 途中で切れても、前の版を残す。
            shutil.copy2(path, temporary)
            temporary.replace(target)
    except OSError as exc:
        _log.warning("ミラーに書けません: %s: %s", target_root, exc)


@contextlib.contextmanager
def _locked(run_dir: Path):
    with open(run_dir / "lock", "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ConfigError(f"この run は実行中です（二重起動）: {run_dir.name}") from exc
        yield handle


def _spawn_process(run_dir: Path, method: str, lock_fd: int) -> int:
    """worker を別プロセスで動かし、出力を logs/<method>.log と標準エラーに出す。"""
    log = run_dir / "logs" / f"{method}.log"
    log.parent.mkdir(exist_ok=True)
    command = [sys.executable, "-m", "docling_benchmark", "worker", "--run", str(run_dir), "--method", method]
    with (
        open(log, "a", encoding="utf-8") as handle,
        subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", pass_fds=(lock_fd,)
        ) as process,
    ):
        for line in process.stdout:
            handle.write(line)
            handle.flush()
            sys.stderr.write(line)
    return process.returncode


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, text: str) -> str:
    """一時名で書いてから改名し、SHA-256 を返す（中断で壊れた成果物を残さない）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    return sha256_of(path)


def _write_json(path: Path, data: dict) -> None:
    _write(path, json.dumps(data, ensure_ascii=False, indent=1, default=str))
