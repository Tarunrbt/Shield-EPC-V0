"""Deterministic validation for artifacts exchanged between pipeline stages."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any


class ArtifactValidationError(ValueError):
    """Raised when a required stage artifact is missing or invalid."""


STAGE2_NAMES = {
    "claude_validate",
    "groq_validate",
    "deepseek_validate",
}


def load_json_object(path: Path, stage: str) -> dict[str, Any]:
    if not path.is_file():
        raise ArtifactValidationError(
            f"{stage}: required artifact is missing or not a file: {path}"
        )

    try:
        with path.open("r", encoding="utf-8-sig") as artifact_file:
            data = json.load(artifact_file)
    except json.JSONDecodeError as error:
        raise ArtifactValidationError(
            f"{stage}: malformed JSON in {path} "
            f"(line {error.lineno}, column {error.colno})"
        ) from error
    except UnicodeDecodeError as error:
        raise ArtifactValidationError(
            f"{stage}: invalid UTF-8 in {path}"
        ) from error
    except OSError as error:
        raise ArtifactValidationError(
            f"{stage}: could not read {path}: {error}"
        ) from error

    if not isinstance(data, dict):
        raise ArtifactValidationError(
            f"{stage}: {path} must contain a JSON object"
        )
    return data


def validate_stage1_artifact(path: Path) -> dict[str, Any]:
    stage = "stage1_preprocess"
    data = load_json_object(path, stage)

    if data.get("status") != "ok":
        raise ArtifactValidationError(
            f"{stage}: {path} status must be 'ok'"
        )
    for field in ("source_file", "model", "title", "summary"):
        value = data.get(field)
        if type(value) is not str or not value.strip():
            raise ArtifactValidationError(
                f"{stage}: {path} field '{field}' must be a non-empty string"
            )

    raw_text_length = data.get("raw_text_length")
    if type(raw_text_length) is not int or raw_text_length <= 0:
        raise ArtifactValidationError(
            f"{stage}: {path} field 'raw_text_length' must be a positive integer"
        )

    sections = data.get("sections")
    if not isinstance(sections, list):
        raise ArtifactValidationError(
            f"{stage}: {path} field 'sections' must be a list"
        )
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            raise ArtifactValidationError(
                f"{stage}: {path} sections[{index}] must be an object"
            )
        for field in ("heading", "content"):
            if type(section.get(field)) is not str:
                raise ArtifactValidationError(
                    f"{stage}: {path} sections[{index}].{field} must be a string"
                )

    key_points = data.get("key_points")
    if not isinstance(key_points, list) or any(
        type(point) is not str for point in key_points
    ):
        raise ArtifactValidationError(
            f"{stage}: {path} field 'key_points' must be a list of strings"
        )
    return data


def validate_stage2_artifact(path: Path) -> dict[str, Any]:
    stage = "stage2_validation"
    data = load_json_object(path, stage)

    stage_name = data.get("stage")
    if type(stage_name) is not str or stage_name not in STAGE2_NAMES:
        raise ArtifactValidationError(
            f"{stage}: {path} field 'stage' must identify a supported validator"
        )
    if data.get("status") not in ("pass", "fail"):
        raise ArtifactValidationError(
            f"{stage}: {path} field 'status' must be 'pass' or 'fail'"
        )
    if "input_from" not in data or (
        data["input_from"] is not None
        and type(data["input_from"]) is not str
    ):
        raise ArtifactValidationError(
            f"{stage}: {path} field 'input_from' must be a string or null"
        )
    if type(data.get("note")) is not str:
        raise ArtifactValidationError(
            f"{stage}: {path} field 'note' must be a string"
        )

    checks = data.get("checks")
    if not isinstance(checks, dict):
        raise ArtifactValidationError(
            f"{stage}: {path} field 'checks' must be an object"
        )
    required_checks = (
        "human_in_the_loop_respected",
        "architecture_bypass_detected",
        "envelope_schema_valid",
    )
    for check in required_checks:
        if type(checks.get(check)) is not bool:
            raise ArtifactValidationError(
                f"{stage}: {path} checks.{check} must be a Boolean"
            )

    expected_checks_passed = (
        checks["human_in_the_loop_respected"] is True
        and checks["architecture_bypass_detected"] is False
        and checks["envelope_schema_valid"] is True
    )
    if type(data.get("checks_passed")) is not bool:
        raise ArtifactValidationError(
            f"{stage}: {path} field 'checks_passed' must be a Boolean"
        )
    if data["checks_passed"] is not expected_checks_passed:
        raise ArtifactValidationError(
            f"{stage}: {path} checks_passed conflicts with checks"
        )

    expected_status = "pass" if expected_checks_passed else "fail"
    if data["status"] != expected_status:
        raise ArtifactValidationError(
            f"{stage}: {path} status conflicts with checks_passed"
        )
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a deterministic pipeline stage artifact"
    )
    parser.add_argument("stage", choices=("stage1", "stage2"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)

    validator = (
        validate_stage1_artifact
        if args.stage == "stage1"
        else validate_stage2_artifact
    )
    try:
        validator(args.path)
    except ArtifactValidationError as error:
        print(f"::error::{error}", file=sys.stderr)
        return 1

    print(f"[ARTIFACT] {args.stage} valid: {args.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
