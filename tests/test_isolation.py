"""Two servers with distinct roots cannot see each other's files."""

from __future__ import annotations

from pathlib import Path

from repo_mcp.config import config_from_dict
from repo_mcp.server import create_server

from .conftest import Caller, git, write_files


def _instance(root: Path) -> Caller:
    return Caller(
        create_server(
            config_from_dict({"name": root.name, "repository": {"root": str(root)}}, root)
        )
    )


def test_two_instances_are_isolated(tmp_path: Path) -> None:
    a, b = tmp_path / "project-a", tmp_path / "project-b"
    write_files(a, {"only_a.md": "ALPHA_MARKER\n"})
    write_files(b, {"only_b.md": "BRAVO_MARKER\n"})
    for root in (a, b):
        git(root, "init", "-q", "-b", "main")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", f"init {root.name}")
    ca, cb = _instance(a), _instance(b)

    assert ca("read_file", path="only_a.md")["total_lines"] == 1
    for path in ("only_b.md", "../project-b/only_b.md", str(b / "only_b.md")):
        assert ca.error("read_file", path=path)
    for path in ("only_a.md", "../project-a/only_a.md", str(a / "only_a.md")):
        assert cb.error("read_file", path=path)

    assert ca("search_text", query="BRAVO_MARKER")["matches"] == []
    assert cb("search_text", query="ALPHA_MARKER")["matches"] == []
    assert [f["path"] for f in ca("list_files")["files"]] == ["only_a.md"]
    assert [c["subject"] for c in ca("git_log")["commits"]] == ["init project-a"]
    assert "unknown root" in ca.error("read_file", root="project-b", path="only_b.md")
    assert ca("get_repository_info")["name"] == "project-a"
