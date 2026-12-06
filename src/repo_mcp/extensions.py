"""Trusted project extensions.

An extension is a callable ``register_tools(server, context)`` in an installed module
(``my_project.mcp_tools``) or a local ``.py`` file named in the configuration. It runs once at
startup and registers tools on the FastMCP server.

Trust boundary: extensions are arbitrary Python code running with the server's permissions.
The core access policy does NOT sandbox them. Only enable code you trust, and rely on container
isolation and restricted mounts for hard boundaries. ``ExtensionContext`` offers policy-checked
helpers so that well-behaved extensions apply the same rules as the built-in tools.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import inspect
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastmcp import FastMCP

from .config import Config, is_file_extension, split_extension_spec
from .policy import Budget, Entry, Policy
from .tools.filesystem import read_text_lines


class ExtensionError(Exception):
    """An extension could not be loaded or registered. Startup fails."""


@dataclass(frozen=True)
class ExtensionContext:
    """What an extension receives besides the server."""

    config: Config
    policy: Policy

    @property
    def root_names(self) -> list[str]:
        return sorted(self.policy.roots)

    def read_text(self, path: str, root: str = "repo") -> str:
        """Read a text file through the access policy (raises a client-safe error if denied)."""
        _, _, lines, _ = read_text_lines(self.policy, root, path)
        return "\n".join(lines)

    def read_bytes(self, path: str, root: str = "repo") -> bytes:
        """Read a file's bytes through the access policy, subject to ``max_file_bytes``."""
        return self.policy.read_bytes(self.policy.resolve(root, path, kind="file"))

    def iter_files(self, path: str = ".", root: str = "repo") -> Iterator[str]:
        """Root-relative paths of allowed files below ``path`` (bounded by the scan limits)."""
        start = self.policy.resolve(root, path, kind="dir")
        entry: Entry
        for entry in self.policy.walk(start, Budget(self.policy.limits)):
            if not entry.is_dir:
                yield entry.rel


def _load_callable(spec: str) -> Callable[..., Any]:
    target, func_name = split_extension_spec(spec)
    try:
        if is_file_extension(target):
            path = Path(target)
            # Unique, stable module name per file so two files named alike don't collide.
            digest = hashlib.sha256(str(path).encode()).hexdigest()[:12]
            mod_name = f"repo_mcp_ext_{path.stem}_{digest}"
            module_spec = importlib.util.spec_from_file_location(mod_name, path)
            if module_spec is None or module_spec.loader is None:
                raise ExtensionError(f"cannot load extension file {path.name}")
            module = importlib.util.module_from_spec(module_spec)
            sys.modules[mod_name] = module
            module_spec.loader.exec_module(module)
        else:
            module = importlib.import_module(target)
    except ExtensionError:
        raise
    except Exception as e:
        raise ExtensionError(
            f"failed to import extension {target!r}: {type(e).__name__}: {e}"
        ) from e
    func = getattr(module, func_name, None)
    if not callable(func):
        raise ExtensionError(f"extension {target!r} has no callable {func_name!r}")
    return func  # type: ignore[no-any-return]


def load_extensions(server: FastMCP, config: Config, policy: Policy) -> list[str]:
    """Load configured extensions in order. Returns the names of tools they added.

    Fails on import errors, registration errors and duplicate tool names (the server is created
    with ``on_duplicate="error"``; this also re-checks the tool set before and after).
    """
    context = ExtensionContext(config, policy)
    added: list[str] = []
    for spec in config.extensions:
        func = _load_callable(spec)
        if len(inspect.signature(func).parameters) != 2:
            raise ExtensionError(f"extension {spec!r}: expected register_tools(server, context)")
        before = _tool_names(server)
        try:
            func(server, context)
        except Exception as e:
            raise ExtensionError(
                f"extension {spec!r} failed during registration: {type(e).__name__}: {e}"
            ) from e
        after = _tool_names(server)
        if not before <= after:
            raise ExtensionError(f"extension {spec!r} removed or replaced existing tools")
        added.extend(sorted(after - before))
    return added


def _tool_names(server: FastMCP) -> set[str]:
    import asyncio

    async def names() -> set[str]:
        return {t.name for t in await server.list_tools(run_middleware=False)}

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(names())
    # Called from inside an event loop (e.g. embedding): run in a helper thread.
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        return pool.submit(asyncio.run, names()).result()
