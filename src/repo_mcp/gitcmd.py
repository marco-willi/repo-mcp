"""Hardened, bounded execution of read-only git commands.

Commands use fixed argument lists (no shell), a scrubbed environment that ignores system/global
git config, disabled pagers/external diff/textconv/fsmonitor, no network protocols, a timeout and
an output byte cap.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

# Command-line config overrides repo-local settings that could run external programs.
_SAFE_CONFIG = [
    "core.fsmonitor=false",
    "core.pager=cat",
    "core.hooksPath=" + os.devnull,
    "core.quotePath=false",
    "diff.external=",
    "protocol.allow=never",
    "color.ui=false",
    "log.showSignature=false",
    "submodule.recurse=false",
]

_ENV_KEEP = ("PATH", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP")


class GitError(Exception):
    """git failed, timed out or is unavailable. The message is safe to show to clients."""


@dataclass(frozen=True)
class GitResult:
    stdout: bytes
    truncated: bool


def git_available() -> bool:
    return shutil.which("git") is not None


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in _ENV_KEEP}
    env.update(
        {
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_PAGER": "cat",
            "LC_ALL": "C",
            "HOME": os.devnull,
        }
    )
    return env


def run_git(
    cwd: Path,
    args: list[str],
    *,
    timeout: float,
    max_bytes: int = 16 * 1024 * 1024,
) -> GitResult:
    """Run ``git <args>`` in ``cwd``. Output beyond ``max_bytes`` is dropped and flagged."""
    git = shutil.which("git")
    if git is None:
        raise GitError("git is not installed")
    argv = [git, "--no-pager", "--literal-pathspecs"]
    # The operator chose this root, so trust its repository even if another user owns it (bind
    # mounts). git compares safe.directory with the work-tree top level, which may be an
    # ancestor of the root; list only the root and its ancestors, never a wildcard. Dangerous
    # repo-local settings are neutralized by _SAFE_CONFIG below either way.
    for d in (cwd, *cwd.parents):
        argv += ["-c", f"safe.directory={d}"]
    for item in _SAFE_CONFIG:
        argv += ["-c", item]
    argv += args
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        # Own process group, so a timeout also kills helpers git may have spawned (they would
        # otherwise keep the output pipes open and block the reads below).
        start_new_session=os.name == "posix",
    )
    timed_out = threading.Event()

    def _kill_tree() -> None:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
                return
            except OSError:
                pass
        proc.kill()

    def _kill() -> None:
        timed_out.set()
        _kill_tree()

    timer = threading.Timer(timeout, _kill)
    timer.start()
    stderr_chunks: list[bytes] = []

    def _drain_stderr() -> None:
        # Drain fully (a full pipe would block git) but keep only the beginning.
        stream = proc.stderr
        while stream is not None and (chunk := stream.read(65536)):
            if not stderr_chunks:
                stderr_chunks.append(chunk[:4096])

    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    stderr_thread.start()
    try:
        stdout = proc.stdout
        out = bytearray()
        truncated = False
        while stdout is not None and (chunk := stdout.read(65536)):
            if len(out) + len(chunk) > max_bytes:
                out += chunk[: max_bytes - len(out)]
                truncated = True
                _kill_tree()
                break
            out += chunk
        proc.wait()
    finally:
        timer.cancel()
        stderr_thread.join(timeout=1)
    if timed_out.is_set():
        raise GitError(f"git command timed out after {timeout:g}s")
    if not truncated and proc.returncode != 0:
        # git's stderr can echo paths or refs; keep only a short first line.
        msg = b"".join(stderr_chunks).decode("utf-8", "replace").strip().splitlines()
        first = msg[0][:200] if msg else f"exit code {proc.returncode}"
        raise GitError(f"git failed: {first}")
    return GitResult(bytes(out), truncated)


def is_work_tree(path: Path, timeout: float) -> bool:
    try:
        res = run_git(path, ["rev-parse", "--is-inside-work-tree"], timeout=timeout)
    except GitError:
        return False
    return res.stdout.strip() == b"true"
