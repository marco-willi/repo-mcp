"""Shared fixtures: synthetic repositories and an MCP client helper."""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP

from repo_mcp.config import Config, config_from_dict
from repo_mcp.server import create_server

FILES: dict[str, str | bytes] = {
    "README.md": "# Fixture\n\nThe answer is FINDME_ROOT.\n",
    "docs/guide.md": "# Guide\n\nline two\nFINDME_DOCS here\n",
    "docs/ünïcode.md": "Grüße, 世界 FINDME_UNICODE\n",
    "src/pkg/__init__.py": "",
    "src/pkg/core.py": "def answer():\n    return 42  # FINDME_CODE\n",
    "src/pkg/util.py": "VALUE = 'FINDME_CODE again'\n",
    "data/blob.bin": b"\x00\x01\x02FINDME_BINARY\x00",
    "private/plan.md": "FINDME_PRIVATE secret plan\n",
    "nested/deep/private/x.md": "FINDME_PRIVATE nested\n",
    ".env": "API_KEY=FINDME_ENV\n",
    "config/.env.local": "FINDME_ENV local\n",
    "keys/server.pem": "FINDME_PEM\n",
    "node_modules/lib/index.js": "FINDME_NODE\n",
    "ignored.log": "FINDME_IGNORED\n",
    ".gitignore": "*.log\n",
}


def git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout


def write_files(root: Path, files: dict[str, str | bytes]) -> None:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repository with allowed, excluded and ignored files and two commits."""
    root = tmp_path / "repo"
    root.mkdir()
    write_files(root, FILES)
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")  # ignored.log stays untracked and ignored
    git(root, "commit", "-q", "-m", "initial")
    (root / "src/pkg/core.py").write_text("def answer():\n    return 43  # FINDME_CODE\n")
    (root / "private/plan.md").write_text("FINDME_PRIVATE changed\n")
    git(root, "commit", "-q", "-am", "second")
    return root


@pytest.fixture
def plain_dir(tmp_path: Path) -> Path:
    """A directory that is not a git repository."""
    root = tmp_path / "plain"
    root.mkdir()
    write_files(root, {"a.txt": "alpha\n", "sub/b.txt": "beta\n"})
    return root


def make_config(root: Path, **overrides: Any) -> Config:
    data: dict[str, Any] = {
        "name": "Test",
        "repository": {"root": str(root), "exclude": ["**/private/**"]},
    }
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(data.get(key), dict):
            data[key] = {**data[key], **value}
        else:
            data[key] = value
    return config_from_dict(data, root.parent)


class Caller:
    """Synchronous wrapper around the in-memory FastMCP client."""

    def __init__(self, server: FastMCP) -> None:
        self.server = server

    def __call__(self, tool: str, **args: Any) -> Any:
        async def run() -> Any:
            async with Client(self.server) as c:
                return await c.call_tool(tool, args, raise_on_error=False)

        res = asyncio.run(run())
        if res.is_error:
            raise ToolCallError(res.content[0].text if res.content else "")
        return res.structured_content

    def error(self, tool: str, **args: Any) -> str:
        with pytest.raises(ToolCallError) as exc:
            self(tool, **args)
        return str(exc.value)

    def tools(self) -> list[Any]:
        async def run() -> Any:
            async with Client(self.server) as c:
                return await c.list_tools()

        return list(asyncio.run(run()))


class ToolCallError(Exception):
    pass


@pytest.fixture
def make_caller() -> Callable[..., Caller]:
    def factory(root: Path, **overrides: Any) -> Caller:
        return Caller(create_server(make_config(root, **overrides)))

    return factory


@pytest.fixture
def call(repo: Path, make_caller: Callable[..., Caller]) -> Caller:
    return make_caller(repo)
