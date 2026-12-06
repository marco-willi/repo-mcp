from __future__ import annotations

from pathlib import Path

from .conftest import Caller, write_files


def test_read_file_line_numbers_and_source(call: Caller) -> None:
    res = call("read_file", path="docs/guide.md", start_line=2, end_line=3)
    assert res["content"] == "2\t\n3\tline two\n"
    assert res["source"] == "repo:docs/guide.md#L2-L3"
    assert (res["start_line"], res["end_line"], res["total_lines"]) == (2, 3, 4)
    assert res["truncated"] is False


def test_read_file_end_beyond_eof_is_clamped(call: Caller) -> None:
    res = call("read_file", path="docs/guide.md", start_line=4, end_line=100)
    assert res["end_line"] == 4


def test_read_file_errors(call: Caller) -> None:
    assert "beyond the end" in call.error("read_file", path="docs/guide.md", start_line=50)
    assert "end_line must be" in call.error(
        "read_file", path="docs/guide.md", start_line=3, end_line=2
    )
    assert "binary" in call.error("read_file", path="data/blob.bin")
    assert "not a regular file" in call.error("read_file", path="docs")


def test_read_unicode(call: Caller) -> None:
    res = call("read_file", path="docs/ünïcode.md")
    assert "世界" in res["content"]
    assert res["encoding_errors"] is False


def test_read_file_size_limit(repo: Path, make_caller) -> None:
    write_files(repo, {"big.txt": "x" * 5000})
    call = make_caller(repo, limits={"max_file_bytes": 4096})
    assert "too large" in call.error("read_file", path="big.txt")


def test_read_file_response_truncation(repo: Path, make_caller) -> None:
    write_files(repo, {"long.txt": "".join(f"line {i:05d} " + "y" * 80 + "\n" for i in range(200))})
    call = make_caller(repo, limits={"max_response_bytes": 4096})
    res = call("read_file", path="long.txt")
    assert res["truncated"] is True
    assert res["next_start_line"] == res["end_line"] + 1
    assert len(res["content"].encode()) < 4096
    nxt = call("read_file", path="long.txt", start_line=res["next_start_line"])
    assert nxt["content"].startswith(f"{res['next_start_line']}\t")


def test_get_tree_depth_and_order(call: Caller) -> None:
    res = call("get_tree", depth=1)
    paths = [e["path"] for e in res["entries"]]
    assert paths == sorted(paths)
    assert "docs" in paths and "README.md" in paths
    assert not any("/" in p for p in paths)
    deep = call("get_tree", depth=100)
    assert deep["depth"] == 4 and deep["depth_limited"] is True


def test_list_files_pattern(call: Caller) -> None:
    res = call("list_files", pattern="*.py")
    assert [f["path"] for f in res["files"]] == [
        "src/pkg/__init__.py",
        "src/pkg/core.py",
        "src/pkg/util.py",
    ]
    res = call("list_files", pattern="docs/*.md")
    assert [f["path"] for f in res["files"]] == ["docs/guide.md", "docs/ünïcode.md"]


def test_list_files_pagination_is_deterministic(repo: Path, call: Caller) -> None:
    write_files(repo, {f"many/f{i:03d}.txt": "x" for i in range(25)})
    full = [f["path"] for f in call("list_files", limit=100)["files"]]
    pages: list[str] = []
    cursor = None
    while True:
        res = call("list_files", limit=7, cursor=cursor) if cursor else call("list_files", limit=7)
        pages += [f["path"] for f in res["files"]]
        cursor = res["next_cursor"]
        if not cursor:
            break
    assert pages == full
    assert len(set(pages)) == len(pages)


def test_list_files_limit_capped(repo: Path, make_caller) -> None:
    write_files(repo, {f"many/f{i:03d}.txt": "x" for i in range(30)})
    call = make_caller(repo, limits={"max_results": 10})
    res = call("list_files", limit=1000)
    assert len(res["files"]) == 10 and res["next_cursor"]


def test_invalid_cursor(call: Caller) -> None:
    assert "invalid cursor" in call.error("list_files", cursor="!!notbase64")
    assert "invalid cursor" in call.error("list_files", cursor="eyJhIjoxfQ")  # {"a":1}


def test_scan_budget_marks_incomplete(repo: Path, make_caller) -> None:
    write_files(repo, {f"many/f{i:03d}.txt": "x" for i in range(50)})
    call = make_caller(repo, limits={"max_scan_entries": 20})
    res = call("list_files")
    assert res["incomplete"] is True and res["incomplete_reason"]


def test_get_repository_info(call: Caller) -> None:
    info = call("get_repository_info")
    assert info["name"] == "Test"
    assert info["roots"] == [{"name": "repo", "primary": True}]
    assert {"read_file", "search_text", "git_diff"} <= set(info["capabilities"])
    assert "/" not in str(info["roots"])


def test_tool_groups_can_be_disabled(repo: Path, make_caller) -> None:
    call = make_caller(repo, tools={"filesystem": False, "text_search": False, "git": False})
    assert {t.name for t in call.tools()} == {"get_repository_info"}


def test_additional_root(repo: Path, tmp_path: Path, make_caller) -> None:
    extra = tmp_path / "results"
    write_files(extra, {"run1/metrics.json": '{"acc": 0.9}\n', "raw/dump.txt": "raw\n"})
    call = make_caller(
        repo, additional_roots=[{"name": "results", "path": str(extra), "exclude": ["raw"]}]
    )
    assert call("read_file", root="results", path="run1/metrics.json")["total_lines"] == 1
    assert "not found" in call.error("read_file", root="results", path="raw/dump.txt")
    assert "invalid path" in call.error("read_file", root="results", path="../repo/README.md")
    names = [r["name"] for r in call("get_repository_info")["roots"]]
    assert names == ["repo", "results"]
