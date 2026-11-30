"""
Run Logger — Self-Improvement Layer, Level 1 (Shield EPC HSE pipeline)

Only job: record what happened during a pipeline run.
Does NOT call any AI provider. Does NOT change safety rules,
scoring, or pipeline behavior. Append-only.
"""

import json
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

LOG_DIR = Path(__file__).resolve().parent.parent.parent / "audit" / "learning"
LOG_FILE = LOG_DIR / "run_history.jsonl"


class AuditLogError(OSError):
    """Raised when an audit record cannot be persisted."""


def build_record(
    stage: str,
    status: str,
    input_file: str | None = None,
    output_file: str | None = None,
    provider: str | None = None,
    duration_seconds: float | None = None,
    error: str | None = None,
    notes: str | None = None,
    score: float | None = None,
    findings: Sequence[str] | None = None,
) -> dict[str, Any]:
    record = {
        "run_id": str(uuid.uuid4()),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "stage": stage,
        "provider": provider,
        "input_file": input_file,
        "output_file": output_file,
        "status": status,
        "duration_seconds": duration_seconds,
        "error": error,
        "notes": notes,
    }
    if score is not None:
        record["score"] = score
    if findings is not None:
        record["findings"] = list(findings)
    return record


def append_record(record: dict[str, Any]) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8", newline="\n") as log_file:
            log_file.write(json.dumps(record) + "\n")
    except OSError as error:
        raise AuditLogError(
            f"could not append audit record to {LOG_FILE}: {error}"
        ) from error


def log_run(
    stage: str,
    status: str,
    input_file: str | None = None,
    output_file: str | None = None,
    provider: str | None = None,
    duration_seconds: float | None = None,
    error: str | None = None,
    notes: str | None = None,
    score: float | None = None,
    findings: Sequence[str] | None = None,
) -> dict[str, Any]:
    record = build_record(
        stage=stage,
        status=status,
        input_file=input_file,
        output_file=output_file,
        provider=provider,
        duration_seconds=duration_seconds,
        error=error,
        notes=notes,
        score=score,
        findings=findings,
    )
    append_record(record)
    return record


if __name__ == "__main__":
    log_run(stage="stage1_preprocess", provider="gemini",
             input_file="docs/AI_AGENT_STANDARDS.md",
             output_file="stage1_normalized.json",
             status="success", duration_seconds=4.2)

    log_run(stage="stage2_validation", provider="claude",
             input_file="stage1_normalized.json",
             output_file="stage2_validated.json",
             status="failed",
             error="architecture bypass mitigation missing",
             notes="matches earlier Verification_Report.json finding")

    print(f"Wrote test records to {LOG_FILE}")
