"""版の表記とリリースノート、リリースの手順（scripts/release.sh）を確かめる。"""

import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SHA, OTHER = "a" * 40, "b" * 40
NOT_FOUND = "release not found"


def test_version_file_matches_project_and_has_release_notes():
    # release.sh と同じく、末尾の改行だけを除いて読む。
    version = (REPO / "VERSION").read_bytes().decode().rstrip("\n")
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version)
    assert version == project
    assert (REPO / "docs" / "release-notes" / f"v{version}.md").is_file()


def _stub(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


@pytest.mark.parametrize(
    ("version", "tags", "view_error", "ok", "creates"),
    [
        ("0.1.0\n", "", NOT_FOUND, True, True),
        ("0.1.0\n", f"{SHA}\trefs/tags/v0.1.0\n", NOT_FOUND, True, True),
        ("0.1.0\n", f"{SHA}\trefs/tags/v0.1.0\n", "", True, False),
        ("0.1.0\n", f"{OTHER}\trefs/tags/v0.1.0\n{SHA}\trefs/tags/v0.1.0^{{}}\n", "", True, False),
        ("0.1.0\n", f"{OTHER}\trefs/tags/v0.1.0\n", NOT_FOUND, False, False),
        ("0.1.0\n", f"{OTHER}\trefs/tags/v0.1.0\n", "", False, False),
        ("0.1.0\n", "", "HTTP 502: Bad Gateway", False, False),
        ("0.1.0 \n", "", NOT_FOUND, False, False),
    ],
)
def test_release_script(tmp_path, version, tags, view_error, ok, creates):
    """git と gh を代わりに置いて実行する。gh の呼び出しは calls に残る。"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "VERSION").write_text(version, encoding="utf-8")
    (tmp_path / "tags").write_text(tags, encoding="utf-8")
    _stub(bin_dir / "git", "cat tags")
    _stub(bin_dir / "gh", 'echo "$*" >>calls\n[ "$2" != view ] || [ -z "$VIEW_ERROR" ] || { echo "$VIEW_ERROR" >&2; exit 1; }')
    path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    env = os.environ | {"PATH": path, "GITHUB_SHA": SHA, "VIEW_ERROR": view_error}
    result = subprocess.run(
        ["bash", str(REPO / "scripts" / "release.sh")], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    calls = (tmp_path / "calls").read_text(encoding="utf-8") if (tmp_path / "calls").is_file() else ""
    assert (result.returncode == 0) is ok, result.stderr
    create = f"release create v0.1.0 --target {SHA} --title v0.1.0 --notes-file docs/release-notes/v0.1.0.md"
    assert (create in calls.splitlines()) is creates, calls
    assert creates or "release create" not in calls
