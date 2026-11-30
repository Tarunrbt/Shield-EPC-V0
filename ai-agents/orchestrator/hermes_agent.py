"""Hermes runs the existing provider stages and deterministic evaluator."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PIPELINE_DIR = PROJECT_ROOT / "ai-agents" / "pipeline"
ORCHESTRATOR_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PIPELINE_DIR))
sys.path.insert(0, str(ORCHESTRATOR_DIR))

from artifact_validation import (  # noqa: E402
    ArtifactValidationError,
    validate_stage1_artifact,
    validate_stage2_artifact,
)
from review_verification_report import run_checks  # noqa: E402
from router import (  # noqa: E402
    RoutingError,
    resolve_preprocess,
    resolve_report_provider,
    resolve_validation_provider,
)
from state import StateError, clear_state, load_state, save_state  # noqa: E402

STAGE1_OUT = PROJECT_ROOT / "stage1_normalized.json"
STAGE2_OUT = PROJECT_ROOT / "stage2_validated.json"
REPORT_MD = PROJECT_ROOT / "Verification_Report.md"
REPORT_JSON = PROJECT_ROOT / "Verification_Report.json"


class PipelineExecutionError(RuntimeError):
    """Raised when an external pipeline stage fails."""


def _project_environment() -> dict[str, str]:
    environment = os.environ.copy()
    existing_pythonpath = environment.get("PYTHONPATH")
    pythonpath = [str(PROJECT_ROOT)]
    if existing_pythonpath:
        pythonpath.append(existing_pythonpath)
    environment["PYTHONPATH"] = os.pathsep.join(pythonpath)
    return environment


def run_stage(name: str, command: list[str], environment: dict[str, str]) -> None:
    print(f"\n[HERMES] --- {name} ---")
    print(f"[HERMES] Running: {' '.join(command)}")
    try:
        result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            env=environment,
            check=False,
        )
    except OSError as error:
        raise PipelineExecutionError(
            f"{name} could not start: {error}"
        ) from error
    if result.returncode != 0:
        raise PipelineExecutionError(
            f"{name} failed with exit code {result.returncode}"
        )
    print(f"[HERMES] {name} completed successfully.")


def require_env(stage_name: str, missing: list[str]) -> None:
    if missing:
        raise PipelineExecutionError(
            f"{stage_name} is missing required environment variables: "
            f"{', '.join(missing)}"
        )


def _resolve_input(input_value: str) -> Path:
    path = Path(input_value)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def _validate_report() -> None:
    errors = run_checks(str(REPORT_MD), str(REPORT_JSON))
    if errors:
        raise ArtifactValidationError(
            "stage3_report: generated report failed validation: "
            + "; ".join(errors)
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Hermes Orchestrator (local multi-stage review pipeline)"
    )
    parser.add_argument("--input", required=True, help="Document to review")
    parser.add_argument(
        "--skip-stage1",
        action="store_true",
        help="Reuse a validated stage1_normalized.json.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume from the last validated completed stage.",
    )
    args = parser.parse_args(argv)

    skip_stage1 = args.skip_stage1 or os.environ.get("SKIP_STAGE1") == "1"
    try:
        state = load_state() if args.resume else None
        if args.resume and state is None:
            raise StateError(
                f"--resume was set but {PROJECT_ROOT / '.hermes_state.json'} "
                "was not found; run the full pipeline first"
            )
        resume_from = state["last_completed_stage"] if state else None
        if not args.resume:
            clear_state()

        validation_provider = os.environ.get("VALIDATION_PROVIDER", "")
        report_provider = os.environ.get("REPORT_PROVIDER", "")
        preprocess_script = None
        preprocess_missing: list[str] = []
        validator_script, validator_missing = resolve_validation_provider(
            validation_provider
        )
        report_script, report_missing = resolve_report_provider(report_provider)
        if not (skip_stage1 or resume_from in ("stage1", "stage2")):
            preprocess_script, preprocess_missing = resolve_preprocess()

        environment = _project_environment()
        input_path = _resolve_input(args.input)
        if not skip_stage1 and resume_from is None and not input_path.is_file():
            raise PipelineExecutionError(
                f"input document does not exist or is not a file: {input_path}"
            )

        if resume_from in ("stage1", "stage2") or skip_stage1:
            stage_label = "--resume" if resume_from else "--skip-stage1"
            print(f"\n[HERMES] Reusing validated {STAGE1_OUT.name} ({stage_label}).")
            validate_stage1_artifact(STAGE1_OUT)
            if resume_from is None:
                save_state("stage1", {"stage1": STAGE1_OUT.name})
        else:
            require_env("Stage 1 - Gemini preprocessing", preprocess_missing)
            if preprocess_script is None:
                raise PipelineExecutionError(
                    "Stage 1 preprocessing script could not be resolved"
                )
            run_stage(
                "Stage 1 - Gemini preprocessing",
                [
                    sys.executable,
                    str(preprocess_script),
                    "--input",
                    str(input_path),
                    "--output",
                    str(STAGE1_OUT),
                ],
                environment,
            )
            validate_stage1_artifact(STAGE1_OUT)
            save_state("stage1", {"stage1": STAGE1_OUT.name})

        if resume_from == "stage2":
            print(f"\n[HERMES] Reusing validated {STAGE2_OUT.name} (--resume).")
            validate_stage2_artifact(STAGE2_OUT)
        else:
            require_env(
                f"Stage 2 - {validation_provider} validation", validator_missing
            )
            run_stage(
                f"Stage 2 - {validation_provider} validation",
                [
                    sys.executable,
                    str(validator_script),
                    "--input",
                    str(STAGE1_OUT),
                    "--output",
                    str(STAGE2_OUT),
                ],
                environment,
            )
            validate_stage2_artifact(STAGE2_OUT)
            save_state(
                "stage2",
                {
                    "stage1": STAGE1_OUT.name,
                    "stage2": STAGE2_OUT.name,
                },
            )

        require_env(f"Stage 3 - {report_provider} report", report_missing)
        run_stage(
            "Stage 3 - report generation",
            [
                sys.executable,
                str(report_script),
                "--input",
                str(STAGE2_OUT),
                "--output-md",
                str(REPORT_MD),
                "--output-json",
                str(REPORT_JSON),
            ],
            environment,
        )
        _validate_report()

        print("\n[HERMES] --- Stage 4 - evaluation ---")
        evaluator_path = ORCHESTRATOR_DIR / "evaluator.py"
        try:
            eval_rc = subprocess.run(
                [sys.executable, str(evaluator_path)],
                cwd=PROJECT_ROOT,
                env=environment,
                check=False,
            ).returncode
        except OSError as error:
            raise PipelineExecutionError(
                f"Stage 4 evaluator could not start: {error}"
            ) from error
        if eval_rc == 2:
            print(
                "[HERMES] ::warning:: Stage 4 evaluation FLAGGED. "
                "Human review is required; this is not an approval.",
                file=sys.stderr,
            )
            return 2
        if eval_rc != 0:
            raise PipelineExecutionError(
                f"Stage 4 evaluator failed unexpectedly with exit code {eval_rc}"
            )

        clear_state()
        print("\n[HERMES] Pipeline completed; evaluation status is pass.")
        print(
            f"[HERMES] Outputs: {STAGE1_OUT.name}, {STAGE2_OUT.name}, "
            f"{REPORT_MD.name}, {REPORT_JSON.name}"
        )
        print("[HERMES] Human review is required before approval or field action.")
        return 0
    except (
        ArtifactValidationError,
        PipelineExecutionError,
        RoutingError,
        StateError,
    ) as error:
        print(f"[HERMES] ::error:: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
