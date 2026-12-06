"""Access policy: root boundaries, exclusions, symlink rejection, bounded walking and reading.

Every tool (listing, reading, search, git) goes through this module, so all of them apply the
same rules. Client-supplied paths are always relative to a named root.

Glob semantics (used for mandatory exclusions, configured exclusions and ``list_files`` patterns;
matching is case-insensitive):

* A pattern without ``/`` (e.g. ``*.pem``, ``.env``) matches a single path component at any depth.
* A pattern with ``/`` is anchored at the root (``docs/*.md``). ``**`` matches zero or more
  directories (``**/private/**``). A trailing ``/**`` also matches the directory itself.
* ``*`` and ``?`` never match ``/``; ``[...]`` character classes are supported.
* A path is excluded if the path itself **or any parent directory** matches an exclusion.
"""

from __future__ import annotations

import errno
import os
import re
import stat
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from fastmcp.exceptions import ToolError

from .config import PRIMARY_ROOT, Config, LimitsConfig
from .gitcmd import GitError, is_work_tree, run_git

# Not overridable via configuration or tool arguments.
# fmt: off
MANDATORY_EXCLUDES: tuple[str, ...] = (
    # VCS internals
    ".git", ".hg", ".svn",
    # Environment / secret files
    ".env", ".env.*", "*.env", ".envrc", ".netrc", "_netrc", ".npmrc", ".pypirc", ".pgpass",
    ".git-credentials", ".dockercfg", ".htpasswd", "*.htpasswd",
    "credentials", "credentials.*", "*credentials*.json", "secrets", "secrets.*", ".secrets",
    "*.secret", "*.secrets", "*.token", "*.tfstate", "*.tfstate.*", "*.tfvars",
    # Keys and certificates
    "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "*.gpg",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*",
    # Credential directories
    ".ssh", ".aws", ".azure", ".gcloud", ".gnupg", ".kube", ".docker", ".config",
    # Caches and virtual environments
    "__pycache__", ".venv", "venv", ".tox", ".nox", "node_modules", ".mypy_cache",
    ".pytest_cache", ".ruff_cache", ".cache", ".ipynb_checkpoints", ".terraform",
)
# fmt: on


class RepoError(ToolError):
    """A client-facing error. Messages never contain absolute paths or exception traces."""


def _not_found(root: str, rel: str) -> RepoError:
    # Same message for missing and denied paths, so exclusions don't reveal what exists.
    return RepoError(f"not found or not accessible: {root}:{rel}")


# --------------------------------------------------------------------------------------------
# Glob matching
# --------------------------------------------------------------------------------------------


def _segment_regex(seg: str) -> str:
    out, i = [], 0
    while i < len(seg):
        c = seg[i]
        if c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = seg.find("]", i + 2 if i + 1 < len(seg) and seg[i + 1] in "!^" else i + 1)
            if j == -1:
                out.append(re.escape(c))
            else:
                body = seg[i + 1 : j].replace("\\", "\\\\")
                if body[:1] in ("!", "^"):
                    body = "^" + body[1:]
                out.append(f"[{body}]")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


@dataclass(frozen=True)
class Glob:
    pattern: str
    anchored: bool
    regex: re.Pattern[str]

    @classmethod
    def compile(cls, pattern: str) -> Glob:
        p = pattern.strip().replace("\\", "/")
        if not p or p in ("/", "**"):
            # '**' would hide everything; treat it literally as "match all" anchored
            return cls(pattern, True, re.compile(r".*", re.S))
        anchored = "/" in p.strip("/")
        p = p.strip("/")
        if not anchored:
            return cls(pattern, False, re.compile(_segment_regex(p), re.I | re.S))
        segs = p.split("/")
        rx = ""
        for i, seg in enumerate(segs):
            last = i == len(segs) - 1
            if seg == "**":
                if last:
                    rx = rx.rstrip("/") + ("(?:/.*)?" if rx else ".*")
                else:
                    rx += "(?:[^/]+/)*"
            else:
                rx += _segment_regex(seg) + ("" if last else "/")
        return cls(pattern, True, re.compile(rx, re.I | re.S))

    def match(self, parts: tuple[str, ...]) -> bool:
        """Match the path itself (not its parents)."""
        if not parts:
            return False
        if self.anchored:
            return self.regex.fullmatch("/".join(parts)) is not None
        return self.regex.fullmatch(parts[-1]) is not None


def _excluded_by(globs: list[Glob], parts: tuple[str, ...]) -> bool:
    return any(g.match(parts[:i]) for i in range(1, len(parts) + 1) for g in globs)


# --------------------------------------------------------------------------------------------
# gitignore (convenience only, not a security boundary)
# --------------------------------------------------------------------------------------------


class GitIgnore:
    """Ignored, untracked paths as reported by git (cached briefly)."""

    TTL = 5.0

    def __init__(self, root: Path, timeout: float) -> None:
        self.root = root
        self.timeout = timeout
        self._cache: frozenset[tuple[str, ...]] = frozenset()
        self._stamp = -1e9

    def _load(self) -> frozenset[tuple[str, ...]]:
        now = time.monotonic()
        if now - self._stamp > self.TTL:
            try:
                res = run_git(
                    self.root,
                    [
                        "ls-files",
                        "-z",
                        "--others",
                        "--ignored",
                        "--exclude-standard",
                        "--directory",
                    ],
                    timeout=self.timeout,
                )
                entries = res.stdout.decode("utf-8", "surrogateescape").split("\0")
                self._cache = frozenset(tuple(e.rstrip("/").split("/")) for e in entries if e)
            except GitError:
                # Fail closed would hide the whole repo; gitignore is not a security boundary,
                # so keep the previous (possibly empty) set.
                pass
            self._stamp = now
        return self._cache

    def is_ignored(self, parts: tuple[str, ...]) -> bool:
        ignored = self._load()
        return any(parts[:i] in ignored for i in range(1, len(parts) + 1))


# --------------------------------------------------------------------------------------------
# Roots, resolution and walking
# --------------------------------------------------------------------------------------------


@dataclass
class Root:
    name: str
    path: Path  # resolved real path
    excludes: list[Glob]
    gitignore: GitIgnore | None = None
    # Exact subtrees hidden from read tools (casefolded components), e.g. a review inbox.
    hidden: list[tuple[str, ...]] = field(default_factory=list)

    def is_excluded(self, parts: tuple[str, ...]) -> bool:
        if _excluded_by(self.excludes, parts):
            return True
        if self.hidden:
            folded = tuple(p.casefold() for p in parts)
            if any(folded[: len(h)] == h for h in self.hidden):
                return True
        return self.gitignore is not None and self.gitignore.is_ignored(parts)


@dataclass(frozen=True)
class Resolved:
    root: Root
    parts: tuple[str, ...]
    abs_path: Path

    @property
    def rel(self) -> str:
        return "/".join(self.parts) or "."


@dataclass(frozen=True)
class Entry:
    parts: tuple[str, ...]
    is_dir: bool
    size: int | None

    @property
    def rel(self) -> str:
        return "/".join(self.parts)


@dataclass
class Budget:
    """Caps total scanning effort for one tool call."""

    limits: LimitsConfig
    deadline: float = 0.0
    entries: int = 0
    bytes: int = 0
    reason: str | None = None
    _start: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        self.deadline = self._start + self.limits.timeout_seconds

    def tick(self) -> bool:
        """Account for one scanned entry; False once any budget is exhausted."""
        self.entries += 1
        if self.entries > self.limits.max_scan_entries:
            self.reason = self.reason or "scan entry limit reached"
        elif time.monotonic() > self.deadline:
            self.reason = self.reason or "time limit reached"
        return self.reason is None

    def add_bytes(self, n: int) -> bool:
        self.bytes += n
        if self.bytes > self.limits.max_scan_bytes:
            self.reason = self.reason or "scan byte limit reached"
        return self.reason is None

    @property
    def exhausted(self) -> bool:
        return self.reason is not None


def _is_link(st: os.stat_result) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    # Windows junctions / other reparse points
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


_DRIVE = re.compile(r"^[A-Za-z]:")


class Policy:
    def __init__(self, config: Config) -> None:
        self.config = config
        self.limits = config.limits
        mandatory = [Glob.compile(p) for p in MANDATORY_EXCLUDES]
        repo = config.repository
        self.roots: dict[str, Root] = {}
        repo_root = Path(os.path.realpath(repo.root))
        gitignore = None
        if repo.respect_gitignore and is_work_tree(repo_root, self.limits.timeout_seconds):
            gitignore = GitIgnore(repo_root, self.limits.timeout_seconds)
        self.roots[PRIMARY_ROOT] = Root(
            PRIMARY_ROOT, repo_root, mandatory + [Glob.compile(p) for p in repo.exclude], gitignore
        )
        for extra in config.additional_roots:
            self.roots[extra.name] = Root(
                extra.name,
                Path(os.path.realpath(extra.path)),
                mandatory + [Glob.compile(p) for p in extra.exclude],
            )
        # A review inbox inside a read root is hidden from the read tools: written content must
        # not flow back into normal reads (request files are served by dedicated tools).
        reviews = config.reviews
        if reviews.enabled and reviews.inbox is not None:
            inbox = Path(os.path.realpath(reviews.inbox))
            for root in self.roots.values():
                if root.path in inbox.parents:
                    rel = inbox.relative_to(root.path).parts
                    root.hidden.append(tuple(p.casefold() for p in rel))

    # -- path validation ---------------------------------------------------------------------

    def root(self, name: str) -> Root:
        try:
            return self.roots[name]
        except KeyError:
            raise RepoError(
                f"unknown root {name!r}; available roots: {', '.join(sorted(self.roots))}"
            ) from None

    @staticmethod
    def normalize(path: str) -> tuple[str, ...]:
        """Validate a client path and split it into components. '.' or '' is the root."""
        if not isinstance(path, str) or len(path) > 4096:
            raise RepoError("invalid path")
        if "\0" in path or any(ord(c) < 32 for c in path):
            raise RepoError("invalid path: control characters are not allowed")
        if "\\" in path:
            raise RepoError("invalid path: use '/' as separator; backslashes are not allowed")
        if path.startswith("/") or path.startswith("~") or _DRIVE.match(path):
            raise RepoError(
                "invalid path: absolute paths are not allowed; use a root-relative path"
            )
        parts = tuple(p for p in path.split("/") if p not in ("", "."))
        if any(p == ".." for p in parts):
            raise RepoError("invalid path: '..' is not allowed")
        return parts

    def is_allowed(self, root: Root, parts: tuple[str, ...]) -> bool:
        """Path-string check only (for git paths that may not exist in the worktree)."""
        return not root.is_excluded(parts)

    def resolve(self, root_name: str, path: str = ".", *, kind: str = "any") -> Resolved:
        """Resolve a client path to an existing file/dir inside the root.

        Rejects exclusions and any symlink/junction component. ``kind`` is 'file', 'dir' or 'any'.
        """
        root = self.root(root_name)
        parts = self.normalize(path)
        rel = "/".join(parts) or "."
        if parts and root.is_excluded(parts):
            raise _not_found(root.name, rel)
        current = root.path
        st: os.stat_result | None = None
        try:
            st = os.lstat(current)
            for part in parts:
                current = current / part
                st = os.lstat(current)
                if _is_link(st):
                    raise RepoError(f"symbolic links are not supported: {root.name}:{rel}")
        except FileNotFoundError:
            raise _not_found(root.name, rel) from None
        except NotADirectoryError:
            raise _not_found(root.name, rel) from None
        except OSError:
            raise _not_found(root.name, rel) from None
        # Defense in depth against races and exotic filesystems
        real = Path(os.path.realpath(current))
        if real != root.path and root.path not in real.parents:
            raise _not_found(root.name, rel)
        if st is None:  # unreachable: the root itself is always stat'ed
            raise _not_found(root.name, rel)
        if kind == "file" and not stat.S_ISREG(st.st_mode):
            raise RepoError(f"not a regular file: {root.name}:{rel}")
        if kind == "dir" and not stat.S_ISDIR(st.st_mode):
            raise RepoError(f"not a directory: {root.name}:{rel}")
        return Resolved(root, parts, current)

    # -- reading -------------------------------------------------------------------------------

    def read_bytes(self, res: Resolved, max_bytes: int | None = None) -> bytes:
        """Read a regular file without following symlinks; refuses files over the limit."""
        limit = self.limits.max_file_bytes if max_bytes is None else max_bytes
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        flags |= getattr(os, "O_BINARY", 0)
        try:
            fd = os.open(res.abs_path, flags)
        except OSError as e:
            if e.errno == errno.ELOOP:
                raise RepoError(
                    f"symbolic links are not supported: {res.root.name}:{res.rel}"
                ) from None
            raise _not_found(res.root.name, res.rel) from None
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise RepoError(f"not a regular file: {res.root.name}:{res.rel}")
            if st.st_size > limit:
                raise RepoError(
                    f"file too large: {res.root.name}:{res.rel} is {st.st_size} bytes "
                    f"(limit {limit})"
                )
            with os.fdopen(fd, "rb", closefd=False) as f:
                data = f.read(limit + 1)
        finally:
            os.close(fd)
        if len(data) > limit:
            raise RepoError(f"file too large: {res.root.name}:{res.rel} (limit {limit} bytes)")
        return data

    # -- walking -------------------------------------------------------------------------------

    def walk(
        self,
        start: Resolved,
        budget: Budget,
        *,
        max_depth: int | None = None,
        after: tuple[str, ...] | None = None,
    ) -> Iterator[Entry]:
        """Depth-first, lexicographically ordered walk below ``start`` (exclusive).

        Yields entries whose component tuple is greater than ``after``; subtrees that lie
        entirely before ``after`` are skipped without scanning. Symlinks/junctions and excluded
        paths are skipped silently. Stops when the budget is exhausted.
        """
        root = start.root
        base_depth = len(start.parts)

        def children(dir_parts: tuple[str, ...]) -> list[Entry]:
            path = root.path.joinpath(*dir_parts)
            out: list[Entry] = []
            try:
                with os.scandir(path) as it:
                    items = sorted(it, key=lambda e: e.name)
            except OSError:
                return out
            for e in items:
                if not budget.tick():
                    break
                parts = dir_parts + (e.name,)
                if root.is_excluded(parts):
                    continue
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if _is_link(st) or (hasattr(e, "is_junction") and e.is_junction()):
                    continue
                if stat.S_ISDIR(st.st_mode):
                    out.append(Entry(parts, True, None))
                elif stat.S_ISREG(st.st_mode):
                    out.append(Entry(parts, False, st.st_size))
            return out

        # Children are pushed in reverse so that popping yields lexicographic pre-order, which
        # equals tuple ordering of component paths (the basis for keyset pagination).
        pending = list(reversed(children(start.parts)))
        while pending and not budget.exhausted:
            entry = pending.pop()
            depth = len(entry.parts) - base_depth
            if after is not None and entry.parts < after[: len(entry.parts)]:
                continue  # whole subtree precedes the cursor
            if after is None or entry.parts > after:
                yield entry
            if entry.is_dir and (max_depth is None or depth < max_depth):
                pending.extend(reversed(children(entry.parts)))


def is_binary(data: bytes) -> bool:
    return b"\0" in data[:8192]
