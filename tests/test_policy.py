"""Access policy: path validation, exclusions, symlinks and bypass attempts."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from repo_mcp.policy import Glob

from .conftest import Caller


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("*.pem", "a.pem", True),
        ("*.pem", "x/y/a.pem", True),
        ("*.pem", "a.pem.txt", False),
        ("docs/*.md", "docs/a.md", True),
        ("docs/*.md", "docs/x/a.md", False),
        ("docs/*.md", "x/docs/a.md", False),
        ("**/private/**", "private", True),
        ("**/private/**", "private/a.md", True),
        ("**/private/**", "a/b/private/c/d.md", True),
        ("**/private/**", "privateer/a.md", False),
        ("docs/**/*.md", "docs/a.md", True),
        ("docs/**/*.md", "docs/a/b/c.md", True),
        ("*.MD", "readme.md", True),  # case-insensitive
        ("file?.txt", "file1.txt", True),
        ("file[0-9].txt", "filex.txt", False),
    ],
)
def test_glob(pattern: str, path: str, expected: bool) -> None:
    assert Glob.compile(pattern).match(tuple(path.split("/"))) is expected


BAD_PATHS = [
    "/etc/passwd",
    "../outside.txt",
    "docs/../../outside.txt",
    "..",
    "~/x",
    "C:/Windows/win.ini",
    "c:\\windows",
    "docs\\guide.md",
    "README.md\x00.txt",
]


@pytest.mark.parametrize("path", BAD_PATHS)
def test_rejects_absolute_and_traversal(call: Caller, path: str) -> None:
    assert "invalid path" in call.error("read_file", path=path)


DENIED = [
    ".env",
    "config/.env.local",
    "keys/server.pem",
    "private/plan.md",
    "PRIVATE/plan.md",
    "nested/deep/private/x.md",
    "node_modules/lib/index.js",
    ".git/config",
    ".git/HEAD",
    "ignored.log",  # .gitignore (convenience, not a boundary)
]


@pytest.mark.parametrize("path", DENIED)
def test_denied_paths_read(call: Caller, path: str) -> None:
    msg = call.error("read_file", path=path)
    assert "not found or not accessible" in msg


@pytest.mark.parametrize("path", ["private", ".git", "node_modules", "keys/server.pem"])
def test_denied_paths_listing(call: Caller, path: str) -> None:
    assert "not found or not accessible" in call.error("list_files", path=path)
    assert "not found or not accessible" in call.error("get_tree", path=path)
    assert "not found or not accessible" in call.error("search_text", query="x", path=path)


def test_denied_and_missing_are_indistinguishable(call: Caller) -> None:
    a = call.error("read_file", path="private/plan.md")
    b = call.error("read_file", path="private/nope.md")
    assert a.replace("plan", "X") == b.replace("nope", "X")


def test_listing_and_search_never_reveal_denied(call: Caller) -> None:
    files = [f["path"] for f in call("list_files", limit=100)["files"]]
    tree = [e["path"] for e in call("get_tree", depth=4)["entries"]]
    denied_parts = {"private", ".git", "node_modules", ".env", ".env.local", "server.pem"}
    for listing in (files, tree):
        assert files, listing
        assert not any(denied_parts & set(p.split("/")) or p.endswith(".log") for p in listing), (
            listing
        )
    found = call("search_text", query="FINDME", limit=100)["matches"]
    text = " ".join(m["excerpt"] for m in found)
    for marker in ("FINDME_PRIVATE", "FINDME_ENV", "FINDME_PEM", "FINDME_NODE", "FINDME_IGNORED"):
        assert marker not in text


def test_configured_exclusion_root_level(repo: Path, make_caller) -> None:
    call = make_caller(repo, repository={"root": str(repo), "exclude": ["docs", "*.py"]})
    assert "not found" in call.error("read_file", path="docs/guide.md")
    assert "not found" in call.error("read_file", path="src/pkg/core.py")
    assert call("read_file", path="README.md")["total_lines"] == 3


def test_mandatory_exclusions_cannot_be_overridden(repo: Path, make_caller) -> None:
    call = make_caller(
        repo, repository={"root": str(repo), "exclude": [], "respect_gitignore": False}
    )
    assert "not found" in call.error("read_file", path=".env")
    assert "not found" in call.error("read_file", path=".git/config")
    # Without gitignore support the ignored file becomes visible (it is not a boundary).
    assert call("read_file", path="ignored.log")["total_lines"] == 1


@pytest.mark.skipif(os.name == "nt", reason="symlink creation needs privileges on Windows")
def test_symlinks_rejected(repo: Path, tmp_path: Path, call: Caller) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("FINDME_OUTSIDE\n")
    (repo / "link_dir").symlink_to(outside, target_is_directory=True)
    (repo / "link_file.txt").symlink_to(outside / "secret.txt")
    (repo / "docs/inner_link.md").symlink_to(repo / "README.md")
    (repo / "env_alias.txt").symlink_to(repo / ".env")

    for path in ("link_dir/secret.txt", "link_file.txt", "docs/inner_link.md", "env_alias.txt"):
        msg = call.error("read_file", path=path)
        assert "symbolic links" in msg or "not found" in msg
    assert "symbolic links" in call.error("list_files", path="link_dir")
    listed = [f["path"] for f in call("list_files", limit=100)["files"]]
    assert not any("link" in p or "alias" in p for p in listed)
    found = call("search_text", query="FINDME_OUTSIDE")["matches"]
    assert found == []
    assert call("search_text", query="API_KEY")["matches"] == []


def test_search_cursor_cannot_bypass_policy(call: Caller) -> None:
    from repo_mcp.tools import encode_cursor

    for target in (["private", "plan.md"], [".env"], ["..", "etc", "passwd"]):
        res = call("search_text", query="FINDME", cursor=encode_cursor([target, 0]))
        assert "FINDME_PRIVATE" not in str(res) and "FINDME_ENV" not in str(res)


def test_unknown_root(call: Caller) -> None:
    assert "unknown root" in call.error("read_file", root="etc", path="passwd")
