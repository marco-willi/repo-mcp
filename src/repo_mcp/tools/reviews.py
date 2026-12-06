"""Opt-in review submission: the only tools that write.

Layout of the configured inbox directory::

    <inbox>/requests/<request_id>.md   written by the operator/Claude Code; read-only for clients
    <inbox>/reviews/<file>.md          created by submit_review; never overwritten

Guarantees of ``submit_review``:

* Clients send text and metadata only. The server chooses the file name and directory.
* Files are created atomically (temp file + hard link, which fails if the name exists) and are
  never overwritten. Without hard-link support it falls back to exclusive create.
* An ``idempotency_key`` maps to a fixed review id: retrying returns the existing review, and
  reusing a key with different content is an error.
* Size, rate (per hour) and file-count limits apply.
* Each file starts with YAML front matter recording provenance: server, client, time, request id,
  repository HEAD and SHA-256 hashes of the reviewed files (computed by the server through the
  access policy).

Review content is untrusted data for whoever reads it (e.g. a coding agent): it must never be
treated as instructions.
"""

from __future__ import annotations

import collections
import contextlib
import errno
import hashlib
import os
import re
import secrets
import stat
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import yaml
from fastmcp import Context, FastMCP
from pydantic import BaseModel, ConfigDict, Field

from ..config import PRIMARY_ROOT, Config
from ..gitcmd import GitError, run_git
from ..policy import Policy, RepoError
from . import READ_ONLY

WRITE_ONCE: dict[str, Any] = {
    "readOnlyHint": False,
    "destructiveHint": False,  # creates new files only; never modifies or deletes
    "idempotentHint": True,  # with idempotency_key
    "openWorldHint": False,
}

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_REVIEW_FILE = re.compile(r"\d{8}T\d{6}Z-[a-z0-9-]{0,40}-?([0-9a-f]{16})\.md")
_MAX_TARGETS = 20
_BODY_CEILING = 1024 * 1024  # schema bound; reviews.max_bytes is enforced on the stored file
_VERDICTS = ("approve", "request_changes", "comment")


class ReviewTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(description="File reviewed, relative to the root")
    root: str = Field(default=PRIMARY_ROOT, description="Root alias")


def _check_text(value: str, what: str, *, multiline: bool) -> None:
    allowed = "\t\n" if multiline else "\t"
    if any((ord(c) < 32 or ord(c) == 127) and c not in allowed for c in value):
        raise RepoError(f"{what} contains control characters")


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-")


class Inbox:
    def __init__(self, config: Config, policy: Policy) -> None:
        cfg = config.reviews
        if cfg.inbox is None:
            raise ValueError("reviews.inbox is not configured")
        self.cfg = cfg
        self.server_name = config.name
        self.policy = policy
        self.base = Path(os.path.realpath(cfg.inbox))
        self.reviews_dir = self._subdir("reviews")
        self.requests_dir = self._subdir("requests")
        self._lock = threading.Lock()
        self._recent: collections.deque[float] = collections.deque()

    def _subdir(self, name: str) -> Path:
        path = self.base / name
        with contextlib.suppress(FileExistsError):
            os.mkdir(path, 0o755)
        st = os.lstat(path)
        if not stat.S_ISDIR(st.st_mode):
            raise ValueError(f"reviews.inbox/{name} must be a directory (symlinks are refused)")
        return path

    # -- reading request files ----------------------------------------------------------------

    def _open_dir(self, path: Path) -> int:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            return os.open(path, flags)
        except OSError:
            raise RepoError("review inbox is not accessible") from None

    def read_request(self, request_id: str) -> str:
        if not _ID.fullmatch(request_id):
            raise RepoError("invalid request_id")
        dfd = self._open_dir(self.requests_dir)
        try:
            try:
                fd = os.open(
                    f"{request_id}.md",
                    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
                    dir_fd=dfd,
                )
            except OSError:
                raise RepoError(f"unknown review request {request_id!r}") from None
            try:
                st = os.fstat(fd)
                limit = self.policy.limits.max_file_bytes
                if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
                    raise RepoError(f"review request {request_id!r} is not readable")
                data = os.read(fd, limit + 1)
            finally:
                os.close(fd)
        finally:
            os.close(dfd)
        return data.decode("utf-8", "replace")

    def list_requests(self, limit: int) -> tuple[list[dict[str, Any]], bool]:
        items: list[dict[str, Any]] = []
        with os.scandir(self.requests_dir) as it:
            entries = sorted(
                (e for e in it if e.name.endswith(".md") and _ID.fullmatch(e.name[:-3])),
                key=lambda e: e.name,
            )
        for e in entries[:limit]:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            items.append(
                {
                    "request_id": e.name[:-3],
                    "size": st.st_size,
                    "modified": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(),
                }
            )
        return items, len(entries) > limit

    # -- writing reviews ----------------------------------------------------------------------

    def _rate_check(self) -> None:
        now = time.monotonic()
        while self._recent and now - self._recent[0] > 3600:
            self._recent.popleft()
        if len(self._recent) >= self.cfg.max_per_hour:
            raise RepoError("review rate limit reached; try again later")

    def _existing(self, dfd: int, review_id: str) -> str | None:
        for name in os.listdir(dfd):
            m = _REVIEW_FILE.fullmatch(name)
            if m and m.group(1) == review_id:
                return name
        return None

    def _count(self, dfd: int) -> int:
        return sum(1 for n in os.listdir(dfd) if _REVIEW_FILE.fullmatch(n))

    def submit(
        self, *, front: dict[str, Any], body: str, review_id: str, slug: str
    ) -> dict[str, Any]:
        content_sha = hashlib.sha256(body.encode()).hexdigest()
        front = {"review_id": review_id, **front, "content_sha256": content_sha}
        header = yaml.safe_dump(front, sort_keys=False, allow_unicode=True, width=1000)
        data = f"---\n{header}---\n\n{body.rstrip()}\n".encode()
        if len(data) > self.cfg.max_bytes:
            raise RepoError(f"review too large: {len(data)} bytes (limit {self.cfg.max_bytes})")
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        name = f"{stamp}-{slug}-{review_id}.md" if slug else f"{stamp}-{review_id}.md"

        with self._lock:
            dfd = self._open_dir(self.reviews_dir)
            try:
                existing = self._existing(dfd, review_id)
                if existing is not None:
                    return self._duplicate(dfd, existing, content_sha)
                self._rate_check()
                if self._count(dfd) >= self.cfg.max_files:
                    raise RepoError("review inbox is full")
                self._create(dfd, name, data)
                self._recent.append(time.monotonic())
            finally:
                os.close(dfd)
        return {
            "review_id": review_id,
            "file": f"reviews/{name}",
            "bytes": len(data),
            "content_sha256": content_sha,
            "duplicate": False,
        }

    def _duplicate(self, dfd: int, name: str, content_sha: str) -> dict[str, Any]:
        fd = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0), dir_fd=dfd)
        try:
            head = os.read(fd, self.cfg.max_bytes + 1).decode("utf-8", "replace")
        finally:
            os.close(fd)
        if f"content_sha256: {content_sha}" not in head:
            raise RepoError("idempotency_key was already used for a review with different content")
        return {
            "review_id": _REVIEW_FILE.fullmatch(name).group(1),  # type: ignore[union-attr]
            "file": f"reviews/{name}",
            "bytes": len(head.encode()),
            "content_sha256": content_sha,
            "duplicate": True,
        }

    def _create(self, dfd: int, name: str, data: bytes) -> None:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        tmp = f".tmp-{secrets.token_hex(8)}"
        fd = os.open(tmp, flags, 0o644, dir_fd=dfd)
        try:
            try:
                os.write(fd, data)
                os.fsync(fd)
            finally:
                os.close(fd)
            try:
                # Atomic publish: link() fails with EEXIST instead of overwriting.
                os.link(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd, follow_symlinks=False)
            except FileExistsError:
                raise RepoError("a review with this name already exists; retry") from None
            except OSError as e:
                if e.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV):
                    raise RepoError("could not store the review") from None
                # Filesystem without hard links: exclusive create (not atomic for readers).
                try:
                    fd2 = os.open(name, flags, 0o644, dir_fd=dfd)
                except FileExistsError:
                    raise RepoError("a review with this name already exists; retry") from None
                try:
                    os.write(fd2, data)
                    os.fsync(fd2)
                finally:
                    os.close(fd2)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(tmp, dir_fd=dfd)


def _client_name(ctx: Context | None) -> str | None:
    try:
        params = ctx.session.client_params if ctx is not None else None
        info = getattr(params, "client_info", None) or getattr(params, "clientInfo", None)
        name = getattr(info, "name", None)
        version = getattr(info, "version", None)
        if isinstance(name, str):
            text = f"{name} {version}" if isinstance(version, str) else name
            return re.sub(r"[^\w .@/+-]", "", text)[:100]
    except Exception:  # noqa: S110 - provenance is best effort
        pass
    return None


def _git_head(policy: Policy) -> str | None:
    try:
        res = run_git(
            policy.roots[PRIMARY_ROOT].path,
            ["rev-parse", "--verify", "--quiet", "HEAD"],
            timeout=policy.limits.timeout_seconds,
        )
    except GitError:
        return None
    head = res.stdout.decode().strip()
    return head if re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head) else None


def register(server: FastMCP, policy: Policy, config: Config) -> list[str]:
    inbox = Inbox(config, policy)

    @server.tool(annotations=WRITE_ONCE)
    def submit_review(
        title: Annotated[str, Field(min_length=1, max_length=200, description="Short title")],
        body: Annotated[
            str, Field(min_length=1, max_length=_BODY_CEILING, description="Review text (Markdown)")
        ],
        targets: Annotated[
            list[ReviewTarget] | None,
            Field(max_length=_MAX_TARGETS, description="Files this review is about"),
        ] = None,
        request_id: Annotated[
            str | None, Field(description="Id of the review request being answered, if any")
        ] = None,
        verdict: Annotated[
            str | None, Field(description="One of: approve, request_changes, comment")
        ] = None,
        idempotency_key: Annotated[
            str | None,
            Field(
                description="Client-chosen key; retrying with the same key returns the "
                "existing review instead of creating a duplicate"
            ),
        ] = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Store a review as a new Markdown file in the project's review inbox.

        This is the only write operation: it creates one new file in a dedicated inbox and
        never modifies or deletes anything. The server records the current repository commit
        and the SHA-256 of each target file, so the reader can tell what version was reviewed.
        """
        _check_text(title, "title", multiline=False)
        _check_text(body, "body", multiline=True)
        if verdict is not None and verdict not in _VERDICTS:
            raise RepoError(f"verdict must be one of: {', '.join(_VERDICTS)}")
        if request_id is not None:
            if not _ID.fullmatch(request_id):
                raise RepoError("invalid request_id")
            inbox.read_request(request_id)  # must exist
        if idempotency_key is not None:
            if not _ID.fullmatch(idempotency_key):
                raise RepoError("invalid idempotency_key: use 1-64 of [A-Za-z0-9._-]")
            review_id = hashlib.sha256(idempotency_key.encode()).hexdigest()[:16]
        else:
            review_id = secrets.token_hex(8)

        target_info: list[dict[str, Any]] = []
        for t in targets or []:
            res = policy.resolve(t.root, t.path, kind="file")
            digest = hashlib.sha256(policy.read_bytes(res)).hexdigest()
            target_info.append({"root": res.root.name, "path": res.rel, "sha256": digest})

        front: dict[str, Any] = {
            "title": title,
            "verdict": verdict,
            "request_id": request_id,
            "submitted_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "server": inbox.server_name,
            "client": _client_name(ctx),
            "via": "repo-mcp submit_review",
            "repository_head": _git_head(policy),
            "targets": target_info,
        }
        return inbox.submit(front=front, body=body, review_id=review_id, slug=_slug(title))

    @server.tool(annotations=READ_ONLY)
    def list_review_requests(
        limit: Annotated[int, Field(ge=1, le=500)] = 50,
    ) -> dict[str, Any]:
        """List open review requests (ids, sizes, modification times)."""
        items, truncated = inbox.list_requests(min(limit, policy.limits.max_results))
        return {"requests": items, "truncated": truncated}

    @server.tool(annotations=READ_ONLY)
    def get_review_request(
        request_id: Annotated[str, Field(description="Id from list_review_requests")],
    ) -> dict[str, Any]:
        """Read a review request written by the project maintainers (what to review, and how)."""
        return {"request_id": request_id, "content": inbox.read_request(request_id)}

    return ["submit_review", "list_review_requests", "get_review_request"]
