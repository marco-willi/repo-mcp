from __future__ import annotations

from pathlib import Path

from .conftest import Caller, write_files


def test_literal_search(call: Caller) -> None:
    res = call("search_text", query="FINDME_CODE")
    assert [(m["path"], m["line"]) for m in res["matches"]] == [
        ("src/pkg/core.py", 2),
        ("src/pkg/util.py", 1),
    ]
    assert res["matches"][0]["column"] == 18
    assert res["skipped_binary_files"] == 1


def test_search_is_literal_not_regex(repo: Path, call: Caller) -> None:
    write_files(repo, {"re.txt": "a.b\naxb\n(x+\n"})
    assert [m["line"] for m in call("search_text", query="a.b", path="re.txt")["matches"]] == [1]
    assert call("search_text", query="(x+", path="re.txt")["matches"][0]["line"] == 3


def test_search_case_insensitive_and_unicode(call: Caller) -> None:
    assert call("search_text", query="findme_docs")["matches"] == []
    res = call("search_text", query="findme_docs", case_sensitive=False)
    assert res["matches"][0]["path"] == "docs/guide.md"
    assert call("search_text", query="世界")["matches"][0]["path"] == "docs/ünïcode.md"


def test_search_within_path_and_file(call: Caller) -> None:
    assert {m["path"] for m in call("search_text", query="FINDME", path="docs")["matches"]} == {
        "docs/guide.md",
        "docs/ünïcode.md",
    }
    res = call("search_text", query="FINDME", path="src/pkg/core.py")
    assert [m["path"] for m in res["matches"]] == ["src/pkg/core.py"]


def test_search_pagination(repo: Path, call: Caller) -> None:
    write_files(
        repo, {"multi.txt": "".join("hit NEEDLE\n" if i % 2 else "miss\n" for i in range(40))}
    )
    write_files(repo, {"multi2.txt": "NEEDLE\nNEEDLE\n"})
    full = call("search_text", query="NEEDLE", limit=100)["matches"]
    assert len(full) == 22
    got: list[tuple[str, int]] = []
    cursor = None
    while True:
        args = {"query": "NEEDLE", "limit": 5}
        if cursor:
            args["cursor"] = cursor
        res = call("search_text", **args)
        got += [(m["path"], m["line"]) for m in res["matches"]]
        cursor = res["next_cursor"]
        if not cursor:
            break
    assert got == [(m["path"], m["line"]) for m in full]


def test_search_excerpt_bounded(repo: Path, call: Caller) -> None:
    write_files(repo, {"long.txt": "a" * 5000 + "NEEDLE" + "b" * 5000 + "\n"})
    m = call("search_text", query="NEEDLE", path="long.txt")["matches"][0]
    assert "NEEDLE" in m["excerpt"] and len(m["excerpt"]) <= 245


def test_search_skips_large_files(repo: Path, make_caller) -> None:
    write_files(repo, {"big.txt": "NEEDLE\n" + "x" * 5000})
    call = make_caller(repo, limits={"max_file_bytes": 1024})
    res = call("search_text", query="NEEDLE")
    assert res["matches"] == [] and res["skipped_large_files"] == 1


def test_search_rejects_multiline_query(call: Caller) -> None:
    assert "single line" in call.error("search_text", query="a\nb")


def test_search_scan_byte_budget(repo: Path, make_caller) -> None:
    write_files(repo, {f"f{i}.txt": "x" * 2000 + "\n" for i in range(10)})
    call = make_caller(repo, limits={"max_scan_bytes": 5000})
    res = call("search_text", query="NEEDLE")
    assert res["incomplete"] is True and res["next_cursor"]
