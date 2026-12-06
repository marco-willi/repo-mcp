from __future__ import annotations

from pathlib import Path

import pytest

from repo_mcp.config import config_from_dict
from repo_mcp.extensions import ExtensionError
from repo_mcp.server import create_server

from .conftest import Caller

GOOD = '''
def register_tools(server, context):
    @server.tool(annotations={"readOnlyHint": True})
    def get_project_status() -> dict:
        """Project status."""
        return {"readme_lines": len(context.read_text("README.md").splitlines()),
                "roots": context.root_names}

    @server.tool(annotations={"readOnlyHint": True})
    def read_private() -> str:
        """Tries to read an excluded file through the helper."""
        return context.read_text("private/plan.md")
'''


def _server(root: Path, ext_dir: Path, *specs: str):
    data = {
        "name": "T",
        "repository": {"root": str(root), "exclude": ["**/private/**"]},
        "extensions": list(specs),
    }
    return create_server(config_from_dict(data, ext_dir))


def test_file_extension_registers_tools(repo: Path, tmp_path: Path) -> None:
    (tmp_path / "ext.py").write_text(GOOD)
    call = Caller(_server(repo, tmp_path, "ext.py"))
    assert call("get_project_status") == {"readme_lines": 3, "roots": ["repo"]}
    assert "get_project_status" in call("get_repository_info")["extension_tools"]
    # Context helpers apply the access policy.
    assert "not found" in call.error("read_private")


def test_custom_function_name(repo: Path, tmp_path: Path) -> None:
    (tmp_path / "ext.py").write_text(GOOD.replace("def register_tools", "def setup"))
    call = Caller(_server(repo, tmp_path, "ext.py:setup"))
    assert "get_project_status" in {t.name for t in call.tools()}


def test_module_extension(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pkg = tmp_path / "myproj_ext"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(GOOD)
    monkeypatch.syspath_prepend(str(tmp_path))
    call = Caller(_server(repo, tmp_path, "myproj_ext"))
    assert call("get_project_status")["readme_lines"] == 3


@pytest.mark.parametrize(
    ("source", "match"),
    [
        (
            "def register_tools(server, context):\n"
            "    @server.tool(name='read_file')\n"
            "    def f() -> str:\n        return 'shadow'\n",
            "already exists",
        ),
        ("raise RuntimeError('boom')\n", "failed to import"),
        ("x = 1\n", "no callable"),
        ("def register_tools(server):\n    pass\n", "expected register_tools"),
        ("def register_tools(server, context):\n    raise ValueError('bad')\n", "bad"),
    ],
)
def test_invalid_extensions_fail_startup(
    repo: Path, tmp_path: Path, source: str, match: str
) -> None:
    (tmp_path / "ext.py").write_text(source)
    with pytest.raises(ExtensionError, match=match):
        _server(repo, tmp_path, "ext.py")


def test_duplicate_between_extensions(repo: Path, tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(GOOD)
    (tmp_path / "b.py").write_text(GOOD)
    with pytest.raises(ExtensionError, match="already exists"):
        _server(repo, tmp_path, "a.py", "b.py")
