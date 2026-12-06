"""Example project extension for repo-mcp.

Enable it by listing this file under ``extensions:`` in the config. Extensions are trusted code:
they run with the server's permissions and are not sandboxed by the access policy. Prefer the
``context`` helpers, which apply the same access policy as the built-in tools, and wrap your
project's existing functionality instead of duplicating it.
"""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from repo_mcp.extensions import ExtensionContext


def register_tools(server: FastMCP, context: ExtensionContext) -> None:
    @server.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
    def get_project_status() -> dict[str, Any]:
        """Return a summary of the project: number of Python files and documentation pages."""
        files = list(context.iter_files())
        return {
            "python_files": sum(f.endswith(".py") for f in files),
            "docs": sorted(f for f in files if f.startswith("docs/")),
        }
