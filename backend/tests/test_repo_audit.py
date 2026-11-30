from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from repo_audit import audit_repository, build_report


def test_audit_repository_returns_typed_read_only_result(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    empty_folder = root / "empty"
    source_folder = root / "src"
    empty_folder.mkdir(parents=True)
    source_folder.mkdir(parents=True)
    first = source_folder / "first.txt"
    duplicate = source_folder / "duplicate.txt"
    first.write_text("same bytes", encoding="utf-8")
    duplicate.write_text("same bytes", encoding="utf-8")

    result = audit_repository(root)

    assert set(result) == {"empty_folders", "duplicates", "large_files", "stats"}
    assert str(empty_folder) in result["empty_folders"]
    assert len(result["duplicates"]) == 1
    assert set(next(iter(result["duplicates"].values()))) == {
        str(first),
        str(duplicate),
    }
    assert first.read_text(encoding="utf-8") == "same bytes"
    assert duplicate.read_text(encoding="utf-8") == "same bytes"
    assert set(root.rglob("*")) == {
        empty_folder,
        source_folder,
        first,
        duplicate,
    }

    report = build_report(root, result)

    assert any("Mode:           READ-ONLY" in line for line in report)
    assert any("DUPLICATE FILES (1 groups)" in line for line in report)
