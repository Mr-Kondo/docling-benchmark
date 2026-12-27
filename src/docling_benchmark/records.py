"""run の成果物の検査。表示（Notebook のカーネル）からも使うので、標準ライブラリだけに依存する。"""

import hashlib
from pathlib import Path, PurePosixPath


def sha256_of(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _inside(name: str) -> bool:
    path = PurePosixPath(name)
    return not path.is_absolute() and ".." not in path.parts


def artifacts_intact(run_dir: Path, record: dict, rep: int) -> bool:
    """成果物の一覧がそろい、run の中にあって、ハッシュが一致するか。反復1回目は原出力と共通形式を求める。"""
    artifacts = record.get("artifacts") or {}
    if rep == 1 and not all(any(a.startswith(f"{kind}/") for a in artifacts) for kind in ("raw", "common")):
        return False
    return all(
        _inside(name) and (run_dir / name).is_file() and sha256_of(run_dir / name) == digest
        for name, digest in artifacts.items()
    )
