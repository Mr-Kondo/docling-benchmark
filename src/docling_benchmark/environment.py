"""実行環境の情報、device と dtype の解決、メモリとキャッシュの計測。

親プロセスは torch を import しない。torch を使うのは worker だけ。
"""

import hashlib
import importlib.metadata
import os
import platform
import subprocess
import sys
import threading
from pathlib import Path

import psutil

PACKAGES = ("docling", "docling-core", "transformers", "torch", "torchvision", "easyocr", "pypdfium2", "pillow")
_PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = _PACKAGE_DIR.parents[1]


def device_for(requested: str) -> str:
    if requested != "auto":
        return requested
    import torch

    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def dtype_for(requested: str, device: str) -> str:
    """auto は、CUDA が BF16 をハードウェア対応していれば bfloat16、それ以外は float32。"""
    if requested != "auto":
        return requested
    if device == "cuda":
        import torch

        if torch.cuda.is_bf16_supported(including_emulation=False):
            return "bfloat16"
    return "float32"


def _run(args: list[str], cwd: Path | None = None) -> str | None:
    try:
        return subprocess.run(args, cwd=cwd, capture_output=True, text=True, check=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _version(package: str) -> str | None:
    try:
        return importlib.metadata.version(package)
    except importlib.metadata.PackageNotFoundError:
        return None


def collect_environment() -> dict:
    """版と GPU だけを集める（環境変数は記録しない）。"""
    return {
        "python": platform.python_version(),
        "os": platform.platform(),
        "gpu": _run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"]),
        "packages": {name: _version(name) for name in PACKAGES},
    }


def git_info(root: Path = REPO_ROOT) -> dict:
    commit = _run(["git", "rev-parse", "HEAD"], cwd=root)
    if commit is None:
        return {"commit": None, "dirty": None}
    status = _run(["git", "status", "--porcelain"], cwd=root)
    return {"commit": commit, "dirty": None if status is None else bool(status)}


def source_hash() -> str:
    """パッケージの *.py の内容。再開の条件に使う。"""
    digest = hashlib.sha256()
    for path in sorted(_PACKAGE_DIR.rglob("*.py")):
        digest.update(path.relative_to(_PACKAGE_DIR).as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


class MemorySampler:
    """このプロセスの RSS を interval_s ごとに調べ、最大値を持つ。"""

    def __init__(self, interval_s: float = 0.05):
        self.interval_s = interval_s
        self.peak_rss_mb = 0.0
        self._process = psutil.Process()
        self._stop = threading.Event()

    def _sample(self) -> None:
        self.peak_rss_mb = max(self.peak_rss_mb, self._process.memory_info().rss / 2**20)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval_s):
            self._sample()

    def __enter__(self):
        self._stop.clear()
        self._sample()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join()
        self._sample()


def _cuda():
    """torch を読み込み済みで CUDA が使えるときだけ返す（偽の方式の試験で torch を読み込まない）。"""
    torch = sys.modules.get("torch")
    return torch if torch is not None and torch.cuda.is_available() else None


def reset_vram() -> None:
    if torch := _cuda():
        torch.cuda.reset_peak_memory_stats()


def empty_cache() -> None:
    """失敗したページ（OOM など）の後に、GPU のキャッシュを返す。"""
    if torch := _cuda():
        torch.cuda.empty_cache()


def torch_info() -> dict | None:
    """torch を読み込んだプロセス（worker）の版と CUDA。"""
    torch = sys.modules.get("torch")
    if torch is None:
        return None
    device = torch.cuda.get_device_name() if torch.cuda.is_available() else None
    return {"torch": torch.__version__, "cuda": torch.version.cuda, "device": device}


def synchronize() -> None:
    """時計を止める前に、GPU の処理の完了を待つ。"""
    if torch := _cuda():
        torch.cuda.synchronize()


def vram_peak() -> dict:
    """CUDA 以外は未計測（None）。"""
    if torch := _cuda():
        return {
            "allocated_mb": torch.cuda.max_memory_allocated() / 2**20,
            "reserved_mb": torch.cuda.max_memory_reserved() / 2**20,
        }
    return {"allocated_mb": None, "reserved_mb": None}


def model_cache_bytes() -> int:
    """モデルのキャッシュ（Hugging Face と EasyOCR の重み）の大きさ。リンクは数えない。"""
    folders = (
        os.environ.get("HF_HOME", "~/.cache/huggingface"),
        os.environ.get("EASYOCR_MODULE_PATH", "~/.EasyOCR"),
    )
    total = 0
    for folder in folders:
        for path in Path(folder).expanduser().rglob("*"):
            if path.is_file() and not path.is_symlink():
                total += path.stat().st_size
    return total
