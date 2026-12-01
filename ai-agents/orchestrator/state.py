"""Validated, repository-rooted Hermes resume state."""

import json
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
STATE_FILE = PROJECT_ROOT / ".hermes_state.json"
STAGE_OUTPUTS = {
    "stage1": {"stage1": "stage1_normalized.json"},
    "stage2": {
        "stage1": "stage1_normalized.json",
        "stage2": "stage2_validated.json",
    },
}


class StateError(ValueError):
    """Raised when Hermes resume state is malformed or cannot be persisted."""


def _validate_state(state: Any, path: Path) -> dict[str, Any]:
    if not isinstance(state, dict):
        raise StateError(f"resume state {path} must contain a JSON object")

    last_completed_stage = state.get("last_completed_stage")
    if (
        type(last_completed_stage) is not str
        or last_completed_stage not in STAGE_OUTPUTS
    ):
        raise StateError(
            f"resume state {path} has an unsupported last_completed_stage"
        )
    if state.get("status") != "ok":
        raise StateError(f"resume state {path} status must be 'ok'")

    outputs = state.get("outputs")
    if outputs != STAGE_OUTPUTS[last_completed_stage]:
        raise StateError(
            f"resume state {path} outputs do not match "
            f"last_completed_stage={last_completed_stage!r}"
        )
    return state


def save_state(last_completed_stage: str, outputs: dict[str, str]) -> None:
    if (
        type(last_completed_stage) is not str
        or last_completed_stage not in STAGE_OUTPUTS
    ):
        raise StateError(
            f"unsupported last_completed_stage: {last_completed_stage!r}"
        )
    if outputs != STAGE_OUTPUTS[last_completed_stage]:
        raise StateError(
            f"outputs do not match last_completed_stage={last_completed_stage!r}"
        )

    state = {
        "last_completed_stage": last_completed_stage,
        "status": "ok",
        "outputs": outputs,
    }
    temporary_path = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
    try:
        with temporary_path.open("w", encoding="utf-8") as state_file:
            json.dump(state, state_file, indent=2)
            state_file.write("\n")
        temporary_path.replace(STATE_FILE)
    except OSError as error:
        raise StateError(
            f"could not save resume state {STATE_FILE}: {error}"
        ) from error


def load_state() -> dict[str, Any] | None:
    try:
        with STATE_FILE.open("r", encoding="utf-8-sig") as state_file:
            state = json.load(state_file)
    except FileNotFoundError:
        return None
    except json.JSONDecodeError as error:
        raise StateError(
            f"resume state {STATE_FILE} contains malformed JSON "
            f"(line {error.lineno}, column {error.colno})"
        ) from error
    except UnicodeDecodeError as error:
        raise StateError(
            f"resume state {STATE_FILE} contains invalid UTF-8"
        ) from error
    except OSError as error:
        raise StateError(
            f"could not read resume state {STATE_FILE}: {error}"
        ) from error

    return _validate_state(state, STATE_FILE)


def clear_state() -> None:
    try:
        STATE_FILE.unlink(missing_ok=True)
    except OSError as error:
        raise StateError(
            f"could not clear resume state {STATE_FILE}: {error}"
        ) from error
