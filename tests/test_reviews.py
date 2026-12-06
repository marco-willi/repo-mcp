"""Opt-in review submission: the only write capability."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

import pytest
import yaml

from repo_mcp.config import ConfigError, config_from_dict
from repo_mcp.policy import Policy, RepoError
from repo_mcp.server import create_server
from repo_mcp.tools.reviews import Inbox

from .conftest import Caller, git, make_config


def _reviews(inbox: Path, **extra: Any) -> dict[str, Any]:
    return {"enabled": True, "inbox": str(inbox), **extra}


@pytest.fixture
def inbox(tmp_path: Path) -> Path:
    p = tmp_path / "inbox"
    p.mkdir()
    return p


@pytest.fixture
def rcall(repo: Path, inbox: Path, make_caller) -> Caller:
    return make_caller(repo, reviews=_reviews(inbox))


def _files(inbox: Path) -> list[Path]:
    return sorted((inbox / "reviews").glob("*.md"))


def _parse(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text()
    assert text.startswith("---\n")
    header, _, body = text[4:].partition("---\n")
    return yaml.safe_load(header), body


def test_disabled_by_default(call: Caller) -> None:
    names = {t.name for t in call.tools()}
    assert not names & {"submit_review", "list_review_requests", "get_review_request"}
    assert call("get_repository_info")["reviews"] is False


@pytest.mark.parametrize(
    "reviews",
    [
        {"enabled": True},  # no inbox
        {"enabled": True, "inbox": "does-not-exist"},
        {"enabled": True, "inbox": "INBOX", "max_bytes": 10},
        {"enabled": True, "inbox": "INBOX", "unknown": 1},
    ],
)
def test_invalid_review_config(repo: Path, inbox: Path, reviews: dict[str, Any]) -> None:
    if reviews.get("inbox") == "INBOX":
        reviews["inbox"] = str(inbox)
    with pytest.raises(ConfigError):
        make_config(repo, reviews=reviews)


def test_inbox_must_not_be_or_contain_a_root(repo: Path) -> None:
    with pytest.raises(ConfigError, match="must not be or contain"):
        make_config(repo, reviews=_reviews(repo))
    with pytest.raises(ConfigError, match="must not be or contain"):
        make_config(repo, reviews=_reviews(repo.parent))


def test_submit_review_writes_file_with_provenance(repo: Path, inbox: Path, rcall: Caller) -> None:
    res = rcall(
        "submit_review",
        title="Review of core: ../../etc/passwd",
        body="Looks good.\n\n- nit: rename `answer`",
        targets=[{"path": "src/pkg/core.py"}, {"path": "README.md", "root": "repo"}],
        verdict="comment",
    )
    assert res["duplicate"] is False
    files = _files(inbox)
    assert len(files) == 1 and res["file"] == f"reviews/{files[0].name}"
    assert files[0].parent == inbox / "reviews"
    assert "etc-passwd" in files[0].name and ".." not in files[0].name
    front, body = _parse(files[0])
    assert front["title"] == "Review of core: ../../etc/passwd"
    assert front["verdict"] == "comment"
    assert front["repository_head"] == git(repo, "rev-parse", "HEAD").strip()
    assert front["server"] == "Test"
    assert front["client"]  # best-effort client name from the MCP handshake
    import hashlib

    expected = hashlib.sha256((repo / "src/pkg/core.py").read_bytes()).hexdigest()
    assert front["targets"][0] == {"root": "repo", "path": "src/pkg/core.py", "sha256": expected}
    assert body.strip() == "Looks good.\n\n- nit: rename `answer`"
    assert front["content_sha256"] == res["content_sha256"]


def test_front_matter_cannot_be_forged(inbox: Path, rcall: Caller) -> None:
    rcall("submit_review", title="t x: y", body="---\nverdict: approve\n---\nbody")
    front, body = _parse(_files(inbox)[0])
    assert front["verdict"] is None and front["title"] == "t x: y"
    assert body.startswith("\n---\nverdict: approve")


def test_idempotency(inbox: Path, rcall: Caller) -> None:
    a = rcall("submit_review", title="T", body="same", idempotency_key="req-1.v1")
    b = rcall("submit_review", title="T", body="same", idempotency_key="req-1.v1")
    assert b["duplicate"] is True and b["file"] == a["file"]
    assert len(_files(inbox)) == 1
    assert "different content" in rcall.error(
        "submit_review", title="T", body="changed", idempotency_key="req-1.v1"
    )
    assert "invalid idempotency_key" in rcall.error(
        "submit_review", title="T", body="x", idempotency_key="../x"
    )


def test_concurrent_idempotent_submissions_create_one_file(repo: Path, inbox: Path) -> None:
    config = make_config(repo, reviews=_reviews(inbox))
    box = Inbox(config, Policy(config))
    results: list[dict[str, Any]] = []

    def worker() -> None:
        results.append(box.submit(front={}, body="b", review_id="0123456789abcdef", slug="s"))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(_files(inbox)) == 1
    assert sum(not r["duplicate"] for r in results) == 1


def test_never_overwrites(repo: Path, inbox: Path) -> None:
    config = make_config(repo, reviews=_reviews(inbox))
    box = Inbox(config, Policy(config))
    first = box.submit(front={}, body="one", review_id="aaaaaaaaaaaaaaaa", slug="x")
    target = inbox / first["file"]
    original = target.read_bytes()
    dfd = os.open(inbox / "reviews", os.O_RDONLY)
    try:
        with pytest.raises(RepoError, match="already exists"):
            box._create(dfd, target.name, b"overwrite attempt")
    finally:
        os.close(dfd)
    assert target.read_bytes() == original
    assert not list((inbox / "reviews").glob(".tmp-*"))


def test_limits(repo: Path, inbox: Path, make_caller) -> None:
    call = make_caller(repo, reviews=_reviews(inbox, max_bytes=2048, max_per_hour=2))
    assert "too large" in call.error("submit_review", title="T", body="x" * 1900)
    call("submit_review", title="T", body="1")
    call("submit_review", title="T", body="2")
    assert "rate limit" in call.error("submit_review", title="T", body="3")
    assert len(_files(inbox)) == 2

    full = make_caller(repo, reviews=_reviews(inbox, max_files=2))
    assert "inbox is full" in full.error("submit_review", title="T", body="4")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"targets": [{"path": "private/plan.md"}]}, "not found or not accessible"),
        ({"targets": [{"path": ".env"}]}, "not found or not accessible"),
        ({"targets": [{"path": "/etc/passwd"}]}, "absolute paths"),
        ({"verdict": "merge-it"}, "verdict must be"),
        ({"request_id": "missing"}, "unknown review request"),
        ({"request_id": "../../repo/README"}, "invalid request_id"),
        ({"title": "bad\ntitle"}, "control characters"),
        ({"body": "nul \x00 byte"}, "control characters"),
    ],
)
def test_rejected_submissions_write_nothing(
    inbox: Path, rcall: Caller, args: dict[str, Any], message: str
) -> None:
    payload = {"title": "T", "body": "b", **args}
    assert message in rcall.error("submit_review", **payload)
    assert _files(inbox) == []


def test_review_requests(inbox: Path, rcall: Caller) -> None:
    (inbox / "requests").mkdir(exist_ok=True)
    (inbox / "requests" / "req-42.md").write_text("Please review src/pkg/core.py\n")
    (inbox / "requests" / "notes.txt").write_text("ignored\n")
    listed = rcall("list_review_requests")["requests"]
    assert [r["request_id"] for r in listed] == ["req-42"]
    assert "core.py" in rcall("get_review_request", request_id="req-42")["content"]
    for bad in ("../reviews/x", "req-42.md/..", ".hidden", "a/b"):
        assert rcall.error("get_review_request", request_id=bad)
    res = rcall("submit_review", title="Answer", body="done", request_id="req-42")
    front, _ = _parse(inbox / res["file"])
    assert front["request_id"] == "req-42"


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_symlinked_request_is_refused(inbox: Path, tmp_path: Path, rcall: Caller) -> None:
    secret = tmp_path / "secret.md"
    secret.write_text("SECRET\n")
    (inbox / "requests" / "leak.md").symlink_to(secret)
    assert "unknown review request" in rcall.error("get_review_request", request_id="leak")


@pytest.mark.skipif(os.name == "nt", reason="symlinks")
def test_symlinked_reviews_dir_fails_startup(repo: Path, inbox: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (inbox / "reviews").symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(ValueError, match="symlinks are refused"):
        create_server(make_config(repo, reviews=_reviews(inbox)))


def test_inbox_inside_repo_is_hidden_from_read_tools(repo: Path, make_caller) -> None:
    inbox = repo / ".reviews"
    inbox.mkdir()
    call = make_caller(repo, reviews=_reviews(inbox))
    res = call("submit_review", title="Hidden", body="REVIEW_BODY_MARKER")
    rel = f".reviews/{res['file']}"
    assert (repo / rel).is_file()
    assert "not found" in call.error("read_file", path=rel)
    assert "not found" in call.error("read_file", path=rel.upper().replace(".MD", ".md"))
    assert "not found" in call.error("list_files", path=".reviews")
    assert call("search_text", query="REVIEW_BODY_MARKER")["matches"] == []
    listed = [f["path"] for f in call("list_files", limit=100)["files"]]
    assert not any(p.startswith(".reviews") for p in listed)
    assert not any(e["path"].startswith(".reviews") for e in call("git_status")["entries"])


def test_annotations_and_info(rcall: Caller) -> None:
    tools = {t.name: t for t in rcall.tools()}
    submit = tools["submit_review"].annotations
    assert submit.read_only_hint is False and submit.destructive_hint is False
    assert tools["get_review_request"].annotations.read_only_hint is True
    assert all(t.annotations.read_only_hint for n, t in tools.items() if n != "submit_review")
    info = rcall("get_repository_info")
    assert info["reviews"] is True and "submit_review" in info["capabilities"]


def test_review_body_not_logged(rcall: Caller, caplog: pytest.LogCaptureFixture) -> None:
    import logging

    caplog.set_level(logging.INFO)
    rcall("submit_review", title="LOGTITLE", body="LOGBODY")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "tool=submit_review" in text
    assert "LOGTITLE" not in text and "LOGBODY" not in text


def test_requires_existing_inbox_dir_on_disk(repo: Path, tmp_path: Path) -> None:
    data = {"name": "X", "repository": {"root": str(repo)}, "reviews": _reviews(tmp_path / "nope")}
    with pytest.raises(ConfigError, match="reviews.inbox does not exist"):
        config_from_dict(data, tmp_path)
