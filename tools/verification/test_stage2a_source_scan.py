from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage2a_source_scan import find_source_references


def _git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=root,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _commit_all(root: Path, message: str) -> None:
    _git(root, "add", "--all")
    _git(root, "commit", "-m", message)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "Stage2A test")
    _git(root, "config", "user.email", "stage2a-test@example.invalid")

    files = {
        "tools/verification/stage2a_verify.sh": (
            'CANDIDATES=("ai-agents/pipeline/groq_preprocess.py")\n'
        ),
        "docs/audits/stage2a/stage2a_classification.txt": (
            "groq_preprocess.py was previously classified unused.\n"
        ),
        "tests/test_import.py": "import groq_preprocess\n",
        "src/comment_only.py": (
            "# import groq_preprocess\n"
            '"""The module groq_preprocess.py was reviewed."""\n'
        ),
        "src/unrelated_loader.py": (
            'subprocess.run(["python", "other/groq_preprocess.py"])\n'
        ),
    }
    for relative_path, content in files.items():
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _commit_all(root, "Add verifier-only references")
    return root


def test_non_source_mentions_do_not_make_candidate_live(repository: Path) -> None:
    assert find_source_references(
        repository, "ai-agents/pipeline/groq_preprocess.py"
    ) == []


@pytest.mark.parametrize(
    "source",
    [
        "import groq_preprocess\n",
        "from groq_preprocess import preprocess\n",
        'importlib.import_module("groq_preprocess")\n',
        'from importlib import import_module as load_module\n'
        'load_module("package.groq_preprocess")\n',
        'import subprocess as process\n'
        'process.run(["python", "ai-agents/pipeline/groq_preprocess.py"])\n',
        'subprocess.run(["python", "ai-agents/pipeline/groq_preprocess.py"])\n',
    ],
)
def test_runtime_import_or_load_makes_candidate_live(
    repository: Path, source: str
) -> None:
    consumer = repository / "src" / "consumer.py"
    consumer.write_text(source, encoding="utf-8")
    _commit_all(repository, "Add source consumer")

    references = find_source_references(
        repository, "ai-agents/pipeline/groq_preprocess.py"
    )

    assert references
    assert references[0].startswith("src/consumer.py:")


def test_source_parse_failure_does_not_become_zero_hits(repository: Path) -> None:
    broken = repository / "src" / "broken.py"
    broken.write_text("def unfinished(:\n", encoding="utf-8")
    _commit_all(repository, "Add invalid Python source")

    with pytest.raises(RuntimeError, match="could not parse"):
        find_source_references(
            repository, "ai-agents/pipeline/groq_preprocess.py"
        )
