from __future__ import annotations

import re
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = REPOSITORY_ROOT / ".github" / "workflows" / "backend-ci.yml"
CONSTRAINTS_PATH = REPOSITORY_ROOT / "constraints-ci.txt"


def test_backend_ci_disables_persisted_checkout_credentials() -> None:
    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    checkout_step = workflow.split(
        "      - name: Check out repository\n", maxsplit=1
    )[1].split("\n      - name: ", maxsplit=1)[0]

    assert "uses: actions/checkout@v4" in checkout_step
    assert re.search(
        r"(?m)^          persist-credentials: false\s*$", checkout_step
    )


def test_backend_ci_installs_with_complete_exact_constraints() -> None:
    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    root_requirements_path = REPOSITORY_ROOT / "requirements.txt"
    root_requirements = [
        line.strip()
        for line in root_requirements_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    constraints = [
        line.strip()
        for line in CONSTRAINTS_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    install_step = workflow.split(
        "      - name: Install dependencies\n", maxsplit=1
    )[1].split("\n      - name: ", maxsplit=1)[0]

    assert "-c constraints-ci.txt" in install_step
    assert "-r requirements.txt" in install_step
    assert "pip==26.3" in install_step
    assert constraints
    assert all(
        re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+-]+", line)
        for line in constraints
    )

    constrained_names = {
        line.split("==", maxsplit=1)[0].lower().replace("_", "-")
        for line in constraints
    }
    root_names = {
        re.split(r"[<=>!~\[]", requirement, maxsplit=1)[0]
        .strip()
        .lower()
        .replace("_", "-")
        for requirement in root_requirements
    }
    assert root_names <= constrained_names
    assert {"pytest", "httpx"} <= constrained_names
