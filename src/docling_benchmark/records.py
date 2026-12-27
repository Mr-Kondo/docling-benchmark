"""run の成果物の検査。表示（Notebook のカーネル）からも使うので、標準ライブラリだけに依存する。"""

import hashlib
from pathlib import Path


def sha256_of(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def artifacts_intact(run_dir: Path, record: dict, name: str, rep: int) -> bool:
    """成果物がそろい、run の中にあって、ハッシュが一致するか。

    name は「方式/文書/p001」。反復1回目は、このページの原出力と共通形式（評価と表示が読む）が一覧に要る。
    """
    artifacts = record.get("artifacts") or {}
    if not isinstance(artifacts, dict):
        return False
    if rep == 1 and not (f"common/{name}.json" in artifacts and any(a.startswith(f"raw/{name}.") for a in artifacts)):
        return False
    root = run_dir.resolve()
    try:
        return all(
            (run_dir / a).resolve().is_relative_to(root) and (run_dir / a).is_file() and sha256_of(run_dir / a) == digest
            for a, digest in artifacts.items()
        )
    except OSError:
        return False
