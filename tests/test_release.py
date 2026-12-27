"""版の表記とリリースノートがそろうことを確かめる（VERSION の push でリリースを作るため）。"""

import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def test_version_file_matches_project_and_has_release_notes():
    version = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert version == project
    assert (REPO / "docs" / "release-notes" / f"v{version}.md").is_file()
