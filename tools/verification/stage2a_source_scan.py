#!/usr/bin/env python3
"""Find static Python source references to a candidate module."""

from __future__ import annotations

import argparse
import ast
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

_EXCLUDED_TOP_LEVEL = {"docs"}
_EXCLUDED_TEST_DIRECTORY_NAMES = {"test", "tests"}
_SOURCE_LAUNCHERS = {
    "importlib.util.spec_from_file_location",
    "runpy.run_path",
    "subprocess.Popen",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "subprocess.run",
}
_DYNAMIC_IMPORTS = {
    "__import__",
    "importlib.import_module",
    "import_module",
    "runpy.run_module",
}


def _is_candidate_module(value: str, module_name: str) -> bool:
    return value == module_name or value.endswith("." + module_name)


def _dotted_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _dotted_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return None


def _is_excluded(relative_path: str, candidate_path: str) -> bool:
    path = PurePosixPath(relative_path)
    if relative_path == candidate_path:
        return True
    if path.parts and path.parts[0] in _EXCLUDED_TOP_LEVEL:
        return True
    if path.parts[:2] == ("tools", "verification"):
        return True
    if any(part in _EXCLUDED_TEST_DIRECTORY_NAMES for part in path.parts):
        return True
    return path.name.startswith("test_") or path.name.endswith("_test.py")


def _matches_candidate_path(value: str, candidate_path: str) -> bool:
    normalized = value.replace("\\", "/")
    candidate_name = PurePosixPath(candidate_path).name
    return (
        normalized == candidate_path
        or normalized.endswith("/" + candidate_path)
        or normalized == candidate_name
    )


def _import_aliases(tree: ast.Module) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                local_name = alias.asname or alias.name.split(".", maxsplit=1)[0]
                aliases[local_name] = (
                    alias.name if alias.asname else local_name
                )
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                if alias.name != "*":
                    aliases[alias.asname or alias.name] = (
                        f"{node.module}.{alias.name}"
                    )
    return aliases


def _canonical_call_name(call: ast.Call, aliases: dict[str, str]) -> str | None:
    call_name = _dotted_name(call.func)
    if call_name is None:
        return None
    root, separator, remainder = call_name.partition(".")
    canonical_root = aliases.get(root, root)
    return f"{canonical_root}{separator}{remainder}"


def _call_references_candidate(
    call: ast.Call,
    module_name: str,
    candidate_path: str,
    aliases: dict[str, str],
) -> bool:
    call_name = _canonical_call_name(call, aliases)
    if call_name in _DYNAMIC_IMPORTS and call.args:
        first_argument = call.args[0]
        if (
            isinstance(first_argument, ast.Constant)
            and isinstance(first_argument.value, str)
            and _is_candidate_module(first_argument.value, module_name)
        ):
            return True

    if call_name in _SOURCE_LAUNCHERS:
        return any(
            isinstance(argument, ast.Constant)
            and isinstance(argument.value, str)
            and _matches_candidate_path(argument.value, candidate_path)
            for argument in ast.walk(call)
            if isinstance(argument, ast.Constant)
        )
    return False


def _node_references_candidate(
    node: ast.AST,
    module_name: str,
    candidate_path: str,
    aliases: dict[str, str],
) -> bool:
    if isinstance(node, ast.Import):
        return any(
            _is_candidate_module(alias.name, module_name)
            for alias in node.names
        )
    if isinstance(node, ast.ImportFrom):
        return (
            node.module is not None
            and _is_candidate_module(node.module, module_name)
        ) or any(
            _is_candidate_module(alias.name, module_name) for alias in node.names
        )
    if isinstance(node, ast.Call):
        return _call_references_candidate(
            node, module_name, candidate_path, aliases
        )
    return False


def find_source_references(
    repository_root: str | os.PathLike[str], candidate_path: str
) -> list[str]:
    """Return tracked Python import/load references, excluding non-source evidence."""
    root = Path(repository_root)
    candidate = PurePosixPath(candidate_path)
    module_name = candidate.stem
    tracked = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.py"],
        cwd=root,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if tracked.returncode != 0:
        detail = tracked.stderr.decode(errors="replace").strip()
        raise RuntimeError(
            f"git ls-files failed with exit code {tracked.returncode}: {detail}"
        )

    references: set[str] = set()
    paths = (
        os.fsdecode(raw_path)
        for raw_path in tracked.stdout.split(b"\0")
        if raw_path
    )
    for relative_path in paths:
        if _is_excluded(relative_path, candidate.as_posix()):
            continue
        source_path = root / Path(relative_path)
        try:
            source = source_path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise RuntimeError(
                f"could not read tracked Python source {relative_path}: {error}"
            ) from error
        try:
            tree = ast.parse(source, filename=relative_path)
        except SyntaxError as error:
            raise RuntimeError(
                f"could not parse tracked Python source {relative_path}: {error}"
            ) from error

        aliases = _import_aliases(tree)
        source_lines = source.splitlines()
        for node in ast.walk(tree):
            if _node_references_candidate(
                node, module_name, candidate.as_posix(), aliases
            ):
                line_number = getattr(node, "lineno", 1)
                line = source_lines[line_number - 1].strip()
                references.add(f"{relative_path}:{line_number}: {line}")

    return sorted(references)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Find static source references to a Python module candidate"
    )
    parser.add_argument("candidate_path")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="Git repository root (default: current directory)",
    )
    args = parser.parse_args(argv)
    try:
        references = find_source_references(args.root, args.candidate_path)
    except RuntimeError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    for reference in references:
        print(reference)
    return 0


if __name__ == "__main__":
    sys.exit(main())
