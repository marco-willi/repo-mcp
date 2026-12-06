from __future__ import annotations

from pathlib import Path

import pytest

from repo_mcp.cli import main
from repo_mcp.config import ConfigError, config_from_dict, load_config


def base(root: Path) -> dict:
    return {"name": "X", "repository": {"root": str(root)}}


def test_defaults(plain_dir: Path) -> None:
    cfg = config_from_dict(base(plain_dir), plain_dir)
    assert cfg.repository.respect_gitignore is True
    assert cfg.tools.filesystem and cfg.tools.text_search and cfg.tools.git
    assert cfg.server.host == "127.0.0.1"
    assert cfg.server.port == 8000
    assert cfg.limits.max_results == 100
    assert cfg.root_paths() == {"repo": plain_dir.resolve()}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(unknown=1),
        lambda d: d["repository"].update(typo=True),
        lambda d: d.update(limits={"max_results": 0}),
        lambda d: d.update(tools={"shell": True}),
        lambda d: d.update(server={"host": "0.0.0.0"}),  # noqa: S104
        lambda d: d.update(server={"host": "0.0.0.0", "allow_non_loopback": True}),  # noqa: S104
        lambda d: d.update(server={"path": "mcp"}),
        lambda d: d.update(additional_roots=[{"name": "repo", "path": "."}]),
        lambda d: d.update(additional_roots=[{"name": "Bad Name", "path": "."}]),
        lambda d: d.update(name=""),
    ],
)
def test_invalid_fields_rejected(plain_dir: Path, mutate) -> None:
    data = base(plain_dir)
    mutate(data)
    with pytest.raises(ConfigError):
        config_from_dict(data, plain_dir)


def test_non_loopback_with_allowed_hosts(plain_dir: Path) -> None:
    data = base(plain_dir)
    data["server"] = {"host": "0.0.0.0", "allow_non_loopback": True, "allowed_hosts": ["repo-mcp"]}  # noqa: S104
    assert config_from_dict(data, plain_dir).server.allowed_hosts == ["repo-mcp"]


def test_missing_root(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="does not exist"):
        config_from_dict(base(tmp_path / "missing"), tmp_path)


def test_overlapping_roots(plain_dir: Path) -> None:
    data = base(plain_dir)
    data["additional_roots"] = [{"name": "sub", "path": str(plain_dir / "sub")}]
    with pytest.raises(ConfigError, match="overlap"):
        config_from_dict(data, plain_dir)


def test_relative_paths_resolve_against_config_dir(tmp_path: Path, plain_dir: Path) -> None:
    cfg_file = tmp_path / "conf" / "repo-mcp.yaml"
    cfg_file.parent.mkdir()
    cfg_file.write_text("name: X\nrepository:\n  root: ../plain\n")
    assert load_config(cfg_file).repository.root == plain_dir.resolve()


def test_invalid_yaml_and_error_hides_values(tmp_path: Path) -> None:
    f = tmp_path / "c.yaml"
    f.write_text("name: X\nrepository: {root: .}\nlimits: {max_results: sk-SECRETVALUE}\n")
    with pytest.raises(ConfigError) as exc:
        load_config(f)
    assert "SECRETVALUE" not in str(exc.value)
    f.write_text("- just\n- a list\n")
    with pytest.raises(ConfigError, match="mapping"):
        load_config(f)


def test_missing_extension_file(plain_dir: Path) -> None:
    data = base(plain_dir)
    data["extensions"] = ["nope.py"]
    with pytest.raises(ConfigError, match="extension file not found"):
        config_from_dict(data, plain_dir)


def test_cli_validate(tmp_path: Path, plain_dir: Path, capsys) -> None:
    f = tmp_path / "c.yaml"
    f.write_text(f"name: Demo\nrepository:\n  root: {plain_dir}\n")
    assert main(["validate", "--config", str(f)]) == 0
    out = capsys.readouterr().out
    assert "configuration OK: Demo" in out
    assert "roots: repo" in out
    assert "read_file" in out
    assert str(plain_dir) not in out  # no host paths in the summary


def test_cli_validate_fails_closed(tmp_path: Path, capsys) -> None:
    f = tmp_path / "c.yaml"
    f.write_text("name: Demo\nrepository:\n  root: ./missing\nbogus: 1\n")
    assert main(["validate", "--config", str(f)]) == 2
    assert "bogus" in capsys.readouterr().err


def test_example_config_validates(capsys) -> None:
    example = Path(__file__).parents[1] / "examples" / "repo-mcp.yaml"
    assert main(["validate", "--config", str(example)]) == 0
    assert "get_project_status" in capsys.readouterr().out
