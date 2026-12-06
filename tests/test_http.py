"""End-to-end over Streamable HTTP: `repo-mcp serve` in a subprocess, real MCP client."""

from __future__ import annotations

import asyncio
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastmcp import Client

EXPECTED_TOOLS = {
    "get_repository_info",
    "get_tree",
    "list_files",
    "read_file",
    "search_text",
    "git_status",
    "git_log",
    "git_diff",
}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def served(repo: Path, tmp_path: Path) -> Iterator[tuple[str, subprocess.Popen[bytes]]]:
    port = _free_port()
    cfg = tmp_path / "repo-mcp.yaml"
    cfg.write_text(
        f"name: HTTP Test\nrepository:\n  root: {repo}\n  exclude: ['**/private/**']\n"
        f"server:\n  port: {port}\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "repo_mcp.cli", "serve", "--config", str(cfg)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 30
    while True:
        try:
            with urllib.request.urlopen(f"{base}/healthz", timeout=1) as r:  # noqa: S310
                if r.status == 200:
                    break
        except OSError:
            pass
        if proc.poll() is not None or time.monotonic() > deadline:
            proc.kill()
            out = proc.stdout.read().decode() if proc.stdout else ""
            pytest.fail(f"server did not start:\n{out}")
        time.sleep(0.2)
    try:
        yield base, proc
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_streamable_http_end_to_end(served: tuple[str, subprocess.Popen[bytes]]) -> None:
    base, _ = served

    async def run() -> None:
        async with Client(f"{base}/mcp") as client:
            tools = {t.name: t for t in await client.list_tools()}
            assert set(tools) == EXPECTED_TOOLS
            for t in tools.values():
                assert t.annotations is not None
                assert t.annotations.read_only_hint is True
                assert t.annotations.destructive_hint is False

            info = await client.call_tool("get_repository_info", {})
            assert info.structured_content["name"] == "HTTP Test"

            res = await client.call_tool("read_file", {"path": "docs/guide.md", "end_line": 1})
            assert res.structured_content["content"] == "1\t# Guide\n"

            res = await client.call_tool("search_text", {"query": "FINDME_CODE"})
            assert len(res.structured_content["matches"]) == 2

            res = await client.call_tool("git_diff", {"ref": "HEAD~1", "to_ref": "HEAD"})
            assert "+    return 43" in res.structured_content["patch"]

            err = await client.call_tool("read_file", {"path": ".env"}, raise_on_error=False)
            assert err.is_error
            assert err.content[0].text == "not found or not accessible: repo:.env"

            err = await client.call_tool("read_file", {"path": "/etc/passwd"}, raise_on_error=False)
            assert err.is_error and "absolute paths are not allowed" in err.content[0].text

            err = await client.call_tool("read_file", {"path": 5}, raise_on_error=False)
            assert err.is_error

            err = await client.call_tool("no_such_tool", {}, raise_on_error=False)
            assert err.is_error

    asyncio.run(run())


def test_foreign_host_header_rejected(served: tuple[str, subprocess.Popen[bytes]]) -> None:
    base, _ = served
    req = urllib.request.Request(  # noqa: S310
        f"{base}/mcp",
        data=b"{}",
        method="POST",
        headers={"Host": "evil.example", "Content-Type": "application/json"},
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=5)  # noqa: S310
    assert exc.value.code == 421


def test_server_log_has_no_content(served: tuple[str, subprocess.Popen[bytes]]) -> None:
    base, proc = served

    async def run() -> None:
        async with Client(f"{base}/mcp") as client:
            await client.call_tool("search_text", {"query": "FINDME_PRIVATE_QUERY"})
            await client.call_tool("read_file", {"path": "README.md"})

    asyncio.run(run())
    proc.terminate()
    out = proc.stdout.read().decode() if proc.stdout else ""
    assert "tool=search_text" in out and "outcome=ok" in out
    assert "FINDME" not in out and "README.md" not in out
