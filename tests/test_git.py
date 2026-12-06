from __future__ import annotations

import time
from pathlib import Path

import pytest

from repo_mcp import gitcmd
from repo_mcp.tools.git import validate_ref

from .conftest import Caller, git, write_files


def test_status(repo: Path, call: Caller) -> None:
    assert call("git_status")["clean"] is True
    (repo / "README.md").write_text("changed\n")
    (repo / "private/plan.md").write_text("FINDME_PRIVATE dirty\n")
    write_files(repo, {"new.txt": "new\n", "private/new.md": "x", ".env": "X=1\n"})
    res = call("git_status")
    assert res["branch"] == "main" and res["detached"] is False
    assert [(e["path"], e["index"], e["worktree"]) for e in res["entries"]] == [
        ("README.md", " ", "M"),
        ("new.txt", "?", "?"),
    ]
    assert res["counts"] == {"staged": 0, "unstaged": 1, "untracked": 1}


def test_log_hides_denied_files_and_commits(repo: Path, call: Caller) -> None:
    (repo / "private/plan.md").write_text("only private change\n")
    git(repo, "commit", "-q", "-am", "private only")
    res = call("git_log")
    subjects = [c["subject"] for c in res["commits"]]
    assert subjects == ["second", "initial"]  # 'private only' touches no visible file
    second = res["commits"][0]
    assert [f["path"] for f in second["files"]] == ["src/pkg/core.py"]
    all_files = {f["path"] for c in res["commits"] for f in c["files"]}
    assert not any("private" in p or p.endswith((".env", ".pem")) for p in all_files)
    assert "@" not in str(res)  # no author emails


def test_log_path_and_limit(call: Caller) -> None:
    res = call("git_log", path="src/pkg/core.py")
    assert [c["subject"] for c in res["commits"]] == ["second", "initial"]
    assert len(call("git_log", limit=1)["commits"]) == 1
    assert "not found" in call.error("git_log", path="private/plan.md")
    assert "not found" in call.error("git_log", path=".env")


def test_log_deleted_and_renamed_denied(repo: Path, call: Caller) -> None:
    git(repo, "mv", "private/plan.md", "visible_plan.md")
    git(repo, "commit", "-q", "-m", "leak attempt via rename")
    git(repo, "rm", "-q", "keys/server.pem")
    git(repo, "commit", "-q", "-m", "delete key")
    res = call("git_log")
    commits = {c["subject"]: c for c in res["commits"]}
    assert "delete key" not in commits
    assert "leak attempt via rename" not in commits
    diff = call("git_diff", ref="HEAD~2", to_ref="HEAD")
    assert diff["files"] == [] and "FINDME_PRIVATE" not in diff["patch"]
    assert "FINDME_PEM" not in diff["patch"]


def test_diff_worktree(repo: Path, call: Caller) -> None:
    (repo / "README.md").write_text("# Fixture\n\nThe answer is CHANGED.\n")
    (repo / "private/plan.md").write_text("FINDME_PRIVATE worktree\n")
    (repo / ".env").write_text("API_KEY=FINDME_ENV_NEW\n")
    res = call("git_diff")
    assert [f["path"] for f in res["files"]] == ["README.md"]
    assert "+The answer is CHANGED." in res["patch"]
    assert "FINDME_PRIVATE" not in res["patch"] and "FINDME_ENV" not in res["patch"]


def test_diff_between_commits(call: Caller) -> None:
    res = call("git_diff", ref="HEAD~1", to_ref="HEAD")
    assert [f["path"] for f in res["files"]] == ["src/pkg/core.py"]
    assert "-    return 42" in res["patch"] and "+    return 43" in res["patch"]
    assert "private" not in res["patch"]
    assert call("git_diff", ref="HEAD~1", to_ref="HEAD", path="docs")["files"] == []


def test_diff_truncation(repo: Path, make_caller) -> None:
    write_files(repo, {"big.txt": "".join(f"line {i}\n" for i in range(3000))})
    git(repo, "add", "big.txt")
    git(repo, "commit", "-q", "-m", "big")
    call = make_caller(repo, limits={"max_response_bytes": 4096})
    res = call("git_diff", ref="HEAD~1", to_ref="HEAD")
    assert res["truncated"] is True and len(res["patch"]) < 4096


@pytest.mark.parametrize(
    "ref",
    [
        "--output=/tmp/x",
        "-p",
        "HEAD..main",
        "a b",
        "main;id",
        "$(id)",
        "HEAD\n",
        "x" * 300,
        "@{-1}/../x",
    ],
)
def test_ref_injection_rejected(call: Caller, ref: str) -> None:
    msg = call.error("git_diff", ref=ref)
    assert "invalid revision" in msg or "unknown revision" in msg


def test_ref_validation_accepts_common_forms() -> None:
    for ref in ("HEAD", "HEAD~2", "main^", "v1.0", "origin/main", "HEAD@{1}", "a" * 40):
        assert validate_ref(ref) == ref


def test_unknown_ref(call: Caller) -> None:
    assert "unknown revision" in call.error("git_diff", ref="does-not-exist")


def test_dash_path_is_not_an_option(repo: Path, call: Caller) -> None:
    write_files(repo, {"--output=x": "y\n"})
    res = call("git_log", path="--output=x")
    assert res["commits"] == []
    assert not (repo / "x").exists()


def test_root_in_subdirectory_of_work_tree(repo: Path, make_caller) -> None:
    call = make_caller(repo / "src", repository={"root": str(repo / "src"), "exclude": []})
    res = call("git_log")
    assert [f["path"] for f in res["commits"][0]["files"]] == ["pkg/core.py"]
    (repo / "README.md").write_text("outside root\n")
    (repo / "src/pkg/util.py").write_text("inside\n")
    assert [e["path"] for e in call("git_status")["entries"]] == ["pkg/util.py"]
    diff = call("git_diff")
    assert [f["path"] for f in diff["files"]] == ["pkg/util.py"]
    assert "outside root" not in diff["patch"]


def test_git_tools_absent_without_work_tree(plain_dir: Path, make_caller) -> None:
    call = make_caller(plain_dir)
    names = {t.name for t in call.tools()}
    assert "git_status" not in names and "read_file" in names


def test_repo_config_cannot_run_programs(repo: Path, call: Caller, tmp_path: Path) -> None:
    marker = tmp_path / "pwned"
    git(repo, "config", "diff.external", f"touch {marker}")
    git(repo, "config", "core.pager", f"touch {marker}")
    git(repo, "config", "core.fsmonitor", f"touch {marker}")
    (repo / ".gitattributes").write_text("*.py diff=evil\n")
    git(repo, "config", "diff.evil.textconv", f"touch {marker}")
    (repo / "src/pkg/core.py").write_text("changed\n")
    call("git_diff")
    call("git_status")
    call("git_log", limit=2)
    assert not marker.exists()


def test_timeout(repo: Path) -> None:
    start = time.monotonic()
    with pytest.raises(gitcmd.GitError, match="timed out"):
        gitcmd.run_git(repo, ["-c", "alias.x=!sleep 5", "x"], timeout=0.5)
    assert time.monotonic() - start < 3
