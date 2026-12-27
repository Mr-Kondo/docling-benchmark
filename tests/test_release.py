"""版の表記とリリースノート、リリースの手順（scripts/release.sh）を確かめる。"""

import os
import re
import subprocess
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SHA, OTHER = "a" * 40, "b" * 40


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


TAG = "refs/tags/v0.1.0"
TAG_REF = f"api repos/{{owner}}/{{repo}}/git/refs -f ref={TAG} -f sha={SHA}"
CREATE = f"release create v0.1.0 --verify-tag --target {SHA} --title v0.1.0 --notes-file docs/release-notes/v0.1.0.md"
# gh の代わり。呼び出しを calls に残し、環境変数で照会や作成を失敗させる。
GH = """echo "$*" >>calls
case "$1 $2" in
  "api --paginate") [ -z "$LIST_ERROR" ] || { echo "$LIST_ERROR" >&2; exit 1; }; printf '%s' "$RELEASED" ;;
  "api "*) exit "${REF_EXIT:-0}" ;;
  "release create") exit "${CREATE_EXIT:-0}" ;;
esac"""


@pytest.mark.parametrize(
    ("version", "tags", "env", "ok", "tags_it", "creates"),
    [
        pytest.param("0.1.0\n", "", {}, True, True, True, id="new"),
        pytest.param("0.1.0\n", f"{SHA}\t{TAG}\n", {}, True, False, True, id="tag-without-release"),
        pytest.param("0.1.0\n", f"{SHA}\t{TAG}\n", {"RELEASED": "v0.1.0"}, True, False, False, id="released"),
        pytest.param(
            "0.1.0\n", f"{OTHER}\t{TAG}\n{SHA}\t{TAG}^{{}}\n", {"RELEASED": "v0.1.0"}, True, False, False, id="annotated"
        ),
        pytest.param("0.1.0\n", f"{OTHER}\t{TAG}\n", {}, False, False, False, id="tag-elsewhere"),
        pytest.param("0.1.0\n", f"{SHA}\t{TAG}\n", {"LIST_ERROR": "HTTP 502"}, False, False, False, id="list-fails"),
        pytest.param("0.1.0\n", "", {"LIST_ERROR": "HTTP 502"}, False, False, False, id="list-fails-new"),
        pytest.param("0.1.0\n", "", {"REF_EXIT": "1"}, False, True, False, id="tag-made-meanwhile"),
        pytest.param("0.1.0\n", "", {"CREATE_EXIT": "1"}, False, True, True, id="create-fails"),
        pytest.param("0.1.0\n", f"{SHA}\t{TAG}\n", {"GIT_EXIT": "128"}, False, False, False, id="git-fails"),
        pytest.param("0.1.0 \n", "", {}, False, False, False, id="bad-version"),
    ],
)
def test_release_script(tmp_path, version, tags, env, ok, tags_it, creates):
    """git と gh を代わりに置いて release.sh を実行する。"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "VERSION").write_text(version, encoding="utf-8")
    (tmp_path / "tags").write_text(tags, encoding="utf-8")
    _stub(bin_dir / "git", 'cat tags; exit "${GIT_EXIT:-0}"')
    _stub(bin_dir / "gh", GH)
    path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    result = subprocess.run(
        ["bash", str(REPO / "scripts" / "release.sh")],
        cwd=tmp_path,
        env=os.environ | {"PATH": path, "GITHUB_SHA": SHA, "LIST_ERROR": "", "RELEASED": ""} | env,
        capture_output=True,
        text=True,
    )
    calls = (tmp_path / "calls").read_text(encoding="utf-8").splitlines() if (tmp_path / "calls").is_file() else []
    assert (result.returncode == 0) is ok, result.stderr
    assert (TAG_REF in calls) is tags_it, calls
    assert (CREATE in calls) is creates, calls
