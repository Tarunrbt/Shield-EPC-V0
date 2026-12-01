import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ai-agents" / "pipeline"))
sys.path.insert(0, str(ROOT / "ai-agents" / "orchestrator"))

import artifact_validation
import hermes_agent
import logger
import review_verification_report
import state


def valid_stage1():
    return {
        "status": "ok",
        "source_file": "input.md",
        "model": "test-model",
        "title": "Test input",
        "summary": "A test summary",
        "raw_text_length": 12,
        "sections": [{"heading": "Section", "content": "Text"}],
        "key_points": ["Point"],
    }


def valid_stage2(status="pass", bypass=False, stage="groq_validate"):
    checks = {
        "human_in_the_loop_respected": True,
        "architecture_bypass_detected": bypass,
        "envelope_schema_valid": True,
    }
    return {
        "stage": stage,
        "status": status,
        "input_from": None,
        "checks": checks,
        "checks_passed": not bypass,
        "note": "",
    }


@pytest.fixture
def claude_stage2_artifact():
    return valid_stage2(stage="claude_validate")


@pytest.fixture
def groq_stage2_artifact():
    return valid_stage2(stage="groq_validate")


@pytest.fixture
def deepseek_stage2_artifact():
    return valid_stage2(stage="deepseek_validate")


def valid_report():
    return {
        "stage": "stage3_report",
        "status": "ok",
        "generated_at": "2026-01-01T00:00:00+00:00",
        "input_from": "groq_validate",
        "recommendations": ["Review controls"],
        "note": "Summary",
    }


def valid_markdown():
    return (
        "# Verification Report\n\n"
        "## Summary\n\nSummary\n\n"
        "## Recommendations\n\n- Review controls\n"
        "Groq validation and reporting completed.\n"
    )


def configure_hermes_main(monkeypatch, tmp_path):
    stage1_path = tmp_path / "stage1_normalized.json"
    stage2_path = tmp_path / "stage2_validated.json"
    report_md_path = tmp_path / "Verification_Report.md"
    report_json_path = tmp_path / "Verification_Report.json"
    stage1_path.write_text(json.dumps(valid_stage1()), encoding="utf-8")

    monkeypatch.setattr(hermes_agent, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(hermes_agent, "STAGE1_OUT", stage1_path)
    monkeypatch.setattr(hermes_agent, "STAGE2_OUT", stage2_path)
    monkeypatch.setattr(hermes_agent, "REPORT_MD", report_md_path)
    monkeypatch.setattr(hermes_agent, "REPORT_JSON", report_json_path)
    monkeypatch.setattr(hermes_agent, "ORCHESTRATOR_DIR", tmp_path)
    monkeypatch.setattr(hermes_agent, "save_state", lambda *args: None)
    monkeypatch.setattr(hermes_agent, "clear_state", lambda: None)
    monkeypatch.setenv("VALIDATION_PROVIDER", "groq")
    monkeypatch.setenv("REPORT_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    monkeypatch.setenv("GROQ_REPORT_MODEL", "test-model")

    return stage1_path, stage2_path, report_md_path, report_json_path


@pytest.mark.parametrize(
    ("contents", "message"),
    [
        (None, "missing or not a file"),
        ("{", "malformed JSON"),
        ("[]", "must contain a JSON object"),
    ],
)
def test_stage1_artifact_rejects_missing_malformed_and_non_object(
    tmp_path, contents, message
):
    artifact = tmp_path / "stage1.json"
    if contents is not None:
        artifact.write_text(contents, encoding="utf-8")

    with pytest.raises(artifact_validation.ArtifactValidationError, match=message):
        artifact_validation.validate_stage1_artifact(artifact)


def test_stage1_artifact_rejects_wrong_field_types(tmp_path):
    artifact = tmp_path / "stage1.json"
    data = valid_stage1()
    data["raw_text_length"] = True
    artifact.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(artifact_validation.ArtifactValidationError, match="raw_text_length"):
        artifact_validation.validate_stage1_artifact(artifact)


def test_stage2_artifact_rejects_malformed_and_inconsistent_checks(tmp_path):
    artifact = tmp_path / "stage2.json"
    artifact.write_text("[]", encoding="utf-8")
    with pytest.raises(artifact_validation.ArtifactValidationError, match="JSON object"):
        artifact_validation.validate_stage2_artifact(artifact)

    malformed_stage = valid_stage2()
    malformed_stage["stage"] = []
    artifact.write_text(json.dumps(malformed_stage), encoding="utf-8")
    with pytest.raises(artifact_validation.ArtifactValidationError, match="supported validator"):
        artifact_validation.validate_stage2_artifact(artifact)

    artifact.write_text(json.dumps(valid_stage2(status="fail")), encoding="utf-8")
    with pytest.raises(artifact_validation.ArtifactValidationError, match="status conflicts"):
        artifact_validation.validate_stage2_artifact(artifact)


def test_stage2_artifact_accepts_a_valid_flagged_result(tmp_path):
    artifact = tmp_path / "stage2.json"
    artifact.write_text(
        json.dumps(valid_stage2(status="fail", bypass=True)), encoding="utf-8"
    )

    validated = artifact_validation.validate_stage2_artifact(artifact)

    assert validated["status"] == "fail"


@pytest.mark.parametrize(
    "fixture_name",
    [
        "claude_stage2_artifact",
        "groq_stage2_artifact",
        "deepseek_stage2_artifact",
    ],
)
def test_stage2_artifact_accepts_each_provider_output(
    request, tmp_path, fixture_name
):
    artifact = tmp_path / "stage2.json"
    producer_output = request.getfixturevalue(fixture_name)
    artifact.write_text(json.dumps(producer_output), encoding="utf-8")

    validated = artifact_validation.validate_stage2_artifact(artifact)

    assert validated == producer_output


def test_report_verifier_matches_stage3_schema_and_allows_empty_recommendations(
    tmp_path,
):
    report_path = tmp_path / "report.json"
    report = valid_report()
    report["recommendations"] = []
    report_path.write_text(
        "\ufeff" + json.dumps(report),
        encoding="utf-8",
    )

    loaded, load_errors = review_verification_report.load_json_report(str(report_path))

    assert load_errors == []
    assert review_verification_report.validate_json_schema(loaded) == []

    report["recommendations"] = [3]
    assert "recommendations must contain only strings" in (
        review_verification_report.validate_json_schema(report)
    )


def test_audit_logger_persists_final_metrics_as_valid_jsonl(monkeypatch, tmp_path):
    log_file = tmp_path / "audit.jsonl"
    monkeypatch.setattr(logger, "LOG_DIR", tmp_path)
    monkeypatch.setattr(logger, "LOG_FILE", log_file)

    record = logger.log_run(
        stage="evaluator",
        status="flagged",
        score=0.5,
        findings=["confirmed architecture-bypass evidence"],
    )
    lines = log_file.read_text(encoding="utf-8").splitlines()

    assert len(lines) == 1
    assert json.loads(lines[0]) == record
    assert record["score"] == 0.5
    assert record["findings"] == ["confirmed architecture-bypass evidence"]


def test_audit_logger_surfaces_write_failures(monkeypatch, tmp_path):
    blocked_directory = tmp_path / "not-a-directory"
    blocked_directory.write_text("blocking file", encoding="utf-8")
    monkeypatch.setattr(logger, "LOG_DIR", blocked_directory)
    monkeypatch.setattr(logger, "LOG_FILE", blocked_directory / "audit.jsonl")

    with pytest.raises(logger.AuditLogError, match="could not append audit record"):
        logger.log_run(stage="evaluator", status="pass")


def test_state_rejects_malformed_and_incomplete_resume_files(monkeypatch, tmp_path):
    state_file = tmp_path / ".hermes_state.json"
    monkeypatch.setattr(state, "STATE_FILE", state_file)

    state_file.write_text("{", encoding="utf-8")
    with pytest.raises(state.StateError, match="malformed JSON"):
        state.load_state()

    state_file.write_text(json.dumps({"last_completed_stage": "stage2"}), encoding="utf-8")
    with pytest.raises(state.StateError, match="status"):
        state.load_state()

    state_file.write_text(
        json.dumps(
            {
                "last_completed_stage": [],
                "status": "ok",
                "outputs": {},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(state.StateError, match="unsupported last_completed_stage"):
        state.load_state()


def test_state_round_trips_valid_progress_and_clears(monkeypatch, tmp_path):
    state_file = tmp_path / ".hermes_state.json"
    monkeypatch.setattr(state, "STATE_FILE", state_file)
    outputs = {"stage1": "stage1_normalized.json"}

    state.save_state("stage1", outputs)
    assert state.load_state() == {
        "last_completed_stage": "stage1",
        "status": "ok",
        "outputs": outputs,
    }

    state.clear_state()
    assert state.load_state() is None


def test_run_stage_uses_project_root_and_reports_nonzero_exit(monkeypatch):
    observed = {}

    def fake_run(command, **kwargs):
        observed.update(kwargs)
        return SimpleNamespace(returncode=7)

    monkeypatch.setattr(hermes_agent.subprocess, "run", fake_run)

    with pytest.raises(hermes_agent.PipelineExecutionError, match="exit code 7"):
        hermes_agent.run_stage("Stage 2", ["python", "stage.py"], {})

    assert observed["cwd"] == hermes_agent.PROJECT_ROOT
    assert observed["check"] is False


def test_run_stage_surfaces_process_start_errors(monkeypatch):
    def failed_start(command, **kwargs):
        raise OSError("executable unavailable")

    monkeypatch.setattr(hermes_agent.subprocess, "run", failed_start)

    with pytest.raises(hermes_agent.PipelineExecutionError, match="could not start"):
        hermes_agent.run_stage("Stage 1", ["missing-python"], {})


def test_skip_stage1_rejects_invalid_artifact(monkeypatch, tmp_path, capsys):
    stage1_path = tmp_path / "stage1_normalized.json"
    stage1_path.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(hermes_agent, "STAGE1_OUT", stage1_path)
    monkeypatch.setenv("VALIDATION_PROVIDER", "groq")
    monkeypatch.setenv("REPORT_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    monkeypatch.setenv("GROQ_REPORT_MODEL", "test-model")

    result = hermes_agent.main(["--skip-stage1", "--input", "unused.md"])

    assert result == 1
    error_output = capsys.readouterr().err
    assert "stage1_preprocess" in error_output
    assert "must contain a JSON object" in error_output


def test_resume_rejects_invalid_stage2_instead_of_skipping(monkeypatch, tmp_path):
    stage1_path = tmp_path / "stage1_normalized.json"
    stage2_path = tmp_path / "stage2_validated.json"
    stage1_path.write_text(json.dumps(valid_stage1()), encoding="utf-8")
    stage2_path.write_text("{", encoding="utf-8")
    monkeypatch.setattr(hermes_agent, "STAGE1_OUT", stage1_path)
    monkeypatch.setattr(hermes_agent, "STAGE2_OUT", stage2_path)
    monkeypatch.setattr(
        hermes_agent,
        "load_state",
        lambda: {
            "last_completed_stage": "stage2",
            "status": "ok",
            "outputs": {
                "stage1": "stage1_normalized.json",
                "stage2": "stage2_validated.json",
            },
        },
    )
    monkeypatch.setenv("VALIDATION_PROVIDER", "groq")
    monkeypatch.setenv("REPORT_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")

    result = hermes_agent.main(["--resume", "--input", "unused.md"])

    assert result == 1


def test_fresh_full_run_clears_stale_state_before_stage1_failure(
    monkeypatch, tmp_path, capsys
):
    configure_hermes_main(monkeypatch, tmp_path)
    input_path = tmp_path / "input.md"
    input_path.write_text("test input", encoding="utf-8")
    state_file = tmp_path / ".hermes_state.json"
    monkeypatch.setattr(state, "STATE_FILE", state_file)
    monkeypatch.setattr(hermes_agent, "clear_state", state.clear_state)
    monkeypatch.setattr(hermes_agent, "load_state", state.load_state)
    monkeypatch.setattr(hermes_agent, "save_state", state.save_state)
    state.save_state(
        "stage2",
        {
            "stage1": "stage1_normalized.json",
            "stage2": "stage2_validated.json",
        },
    )
    monkeypatch.setattr(
        hermes_agent,
        "resolve_preprocess",
        lambda: (tmp_path / "gemini_preprocess.py", []),
    )

    def fail_stage(*args):
        raise hermes_agent.PipelineExecutionError("Stage 1 failed")

    monkeypatch.setattr(hermes_agent, "run_stage", fail_stage)

    result = hermes_agent.main(["--input", "input.md"])

    assert result == 1
    assert state.load_state() is None
    assert "Stage 1 failed" in capsys.readouterr().err

    resume_result = hermes_agent.main(["--resume", "--input", "input.md"])

    assert resume_result == 1
    assert "run the full pipeline first" in capsys.readouterr().err


def test_fresh_skip_stage1_clears_stale_state_before_artifact_failure(
    monkeypatch, tmp_path, capsys
):
    stage1_path, _, _, _ = configure_hermes_main(monkeypatch, tmp_path)
    state_file = tmp_path / ".hermes_state.json"
    monkeypatch.setattr(state, "STATE_FILE", state_file)
    monkeypatch.setattr(hermes_agent, "clear_state", state.clear_state)
    monkeypatch.setattr(hermes_agent, "load_state", state.load_state)
    monkeypatch.setattr(hermes_agent, "save_state", state.save_state)
    stage1_path.write_text("[]", encoding="utf-8")
    state.save_state(
        "stage2",
        {
            "stage1": stage1_path.name,
            "stage2": "stage2_validated.json",
        },
    )

    result = hermes_agent.main(["--skip-stage1", "--input", "unused.md"])

    assert result == 1
    assert state.load_state() is None
    assert "must contain a JSON object" in capsys.readouterr().err

    resume_result = hermes_agent.main(["--resume", "--input", "unused.md"])

    assert resume_result == 1
    assert "run the full pipeline first" in capsys.readouterr().err


@pytest.mark.parametrize(("evaluator_exit", "expected"), [(0, 0), (2, 2)])
def test_hermes_preserves_pass_and_flagged_evaluator_outcomes(
    monkeypatch, tmp_path, evaluator_exit, expected
):
    stage1_path = tmp_path / "stage1_normalized.json"
    stage2_path = tmp_path / "stage2_validated.json"
    report_md_path = tmp_path / "Verification_Report.md"
    report_json_path = tmp_path / "Verification_Report.json"
    stage1_path.write_text(json.dumps(valid_stage1()), encoding="utf-8")

    monkeypatch.setattr(hermes_agent, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(hermes_agent, "STAGE1_OUT", stage1_path)
    monkeypatch.setattr(hermes_agent, "STAGE2_OUT", stage2_path)
    monkeypatch.setattr(hermes_agent, "REPORT_MD", report_md_path)
    monkeypatch.setattr(hermes_agent, "REPORT_JSON", report_json_path)
    monkeypatch.setattr(hermes_agent, "ORCHESTRATOR_DIR", tmp_path)
    monkeypatch.setattr(hermes_agent, "save_state", lambda *args: None)
    cleared = []
    monkeypatch.setattr(hermes_agent, "clear_state", lambda: cleared.append(True))
    monkeypatch.setenv("VALIDATION_PROVIDER", "groq")
    monkeypatch.setenv("REPORT_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    monkeypatch.setenv("GROQ_REPORT_MODEL", "test-model")

    def fake_run_stage(name, command, environment):
        if name.startswith("Stage 2"):
            stage2_path.write_text(json.dumps(valid_stage2()), encoding="utf-8")
        else:
            report_md_path.write_text(valid_markdown(), encoding="utf-8")
            report_json_path.write_text(json.dumps(valid_report()), encoding="utf-8")

    monkeypatch.setattr(hermes_agent, "run_stage", fake_run_stage)
    monkeypatch.setattr(
        hermes_agent.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=evaluator_exit),
    )

    result = hermes_agent.main(["--skip-stage1", "--input", "unused.md"])

    assert result == expected
    assert cleared == ([True, True] if evaluator_exit == 0 else [True])


def test_hermes_main_returns_one_for_stage_subprocess_failure(
    monkeypatch, tmp_path, capsys
):
    configure_hermes_main(monkeypatch, tmp_path)
    monkeypatch.setattr(
        hermes_agent.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=7),
    )

    result = hermes_agent.main(["--skip-stage1", "--input", "unused.md"])

    assert result == 1
    assert "Stage 2 - groq validation failed with exit code 7" in (
        capsys.readouterr().err
    )


def test_hermes_main_returns_one_for_evaluator_exit_one(
    monkeypatch, tmp_path, capsys
):
    _, stage2_path, report_md_path, report_json_path = configure_hermes_main(
        monkeypatch, tmp_path
    )

    def fake_run_stage(name, command, environment):
        if name.startswith("Stage 2"):
            stage2_path.write_text(json.dumps(valid_stage2()), encoding="utf-8")
        else:
            report_md_path.write_text(valid_markdown(), encoding="utf-8")
            report_json_path.write_text(json.dumps(valid_report()), encoding="utf-8")

    monkeypatch.setattr(hermes_agent, "run_stage", fake_run_stage)
    monkeypatch.setattr(
        hermes_agent.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1),
    )

    result = hermes_agent.main(["--skip-stage1", "--input", "unused.md"])

    assert result == 1
    assert "Stage 4 evaluator failed unexpectedly with exit code 1" in (
        capsys.readouterr().err
    )


def test_hermes_main_clears_stale_state_before_audit_error(
    monkeypatch, tmp_path, capsys
):
    _, stage2_path, report_md_path, report_json_path = configure_hermes_main(
        monkeypatch, tmp_path
    )
    saved_states = []
    cleared_states = []
    monkeypatch.setattr(
        hermes_agent, "save_state", lambda *args: saved_states.append(args)
    )
    monkeypatch.setattr(
        hermes_agent, "clear_state", lambda: cleared_states.append(True)
    )

    def fake_run_stage(name, command, environment):
        if name.startswith("Stage 2"):
            stage2_path.write_text(json.dumps(valid_stage2()), encoding="utf-8")
        else:
            report_md_path.write_text(valid_markdown(), encoding="utf-8")
            report_json_path.write_text(json.dumps(valid_report()), encoding="utf-8")

    monkeypatch.setattr(hermes_agent, "run_stage", fake_run_stage)
    monkeypatch.setattr(
        hermes_agent.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=3),
    )

    result = hermes_agent.main(["--skip-stage1", "--input", "unused.md"])
    error_output = capsys.readouterr().err

    assert result == 1
    assert "Stage 4 evaluator failed unexpectedly with exit code 3" in error_output
    assert len(saved_states) == 2
    assert cleared_states == [True]


def test_hermes_main_rejects_invalid_stage3_report(
    monkeypatch, tmp_path, capsys
):
    _, stage2_path, report_md_path, report_json_path = configure_hermes_main(
        monkeypatch, tmp_path
    )
    evaluator_calls = []

    def fake_run_stage(name, command, environment):
        if name.startswith("Stage 2"):
            stage2_path.write_text(json.dumps(valid_stage2()), encoding="utf-8")
        else:
            report_md_path.write_text(valid_markdown(), encoding="utf-8")
            invalid_report = valid_report()
            invalid_report["recommendations"] = [3]
            report_json_path.write_text(
                json.dumps(invalid_report), encoding="utf-8"
            )

    monkeypatch.setattr(hermes_agent, "run_stage", fake_run_stage)
    monkeypatch.setattr(
        hermes_agent.subprocess,
        "run",
        lambda *args, **kwargs: evaluator_calls.append(True),
    )

    result = hermes_agent.main(["--skip-stage1", "--input", "unused.md"])

    assert result == 1
    assert evaluator_calls == []
    assert "stage3_report: generated report failed validation" in (
        capsys.readouterr().err
    )


def test_hermes_stops_before_evaluation_when_stage_output_is_invalid(
    monkeypatch, tmp_path
):
    stage1_path = tmp_path / "stage1_normalized.json"
    stage2_path = tmp_path / "stage2_validated.json"
    stage1_path.write_text(json.dumps(valid_stage1()), encoding="utf-8")
    monkeypatch.setattr(hermes_agent, "STAGE1_OUT", stage1_path)
    monkeypatch.setattr(hermes_agent, "STAGE2_OUT", stage2_path)
    monkeypatch.setattr(hermes_agent, "save_state", lambda *args: None)
    monkeypatch.setenv("VALIDATION_PROVIDER", "groq")
    monkeypatch.setenv("REPORT_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "test-only")
    evaluated = []

    def fake_run_stage(name, command, environment):
        if name.startswith("Stage 2"):
            stage2_path.write_text("{", encoding="utf-8")

    monkeypatch.setattr(hermes_agent, "run_stage", fake_run_stage)
    monkeypatch.setattr(
        hermes_agent.subprocess,
        "run",
        lambda *args, **kwargs: evaluated.append(True),
    )

    result = hermes_agent.main(["--skip-stage1", "--input", "unused.md"])

    assert result == 1
    assert evaluated == []


def test_workflow_dispatch_input_is_not_interpolated_into_shell():
    workflow_path = ROOT / ".github" / "workflows" / "multi-agent-review.yml"
    workflow_lines = workflow_path.read_text(encoding="utf-8").splitlines()
    run_blocks = []
    index = 0

    while index < len(workflow_lines):
        match = re.match(r"^(\s*)run:\s*(.*)$", workflow_lines[index])
        if not match:
            index += 1
            continue

        run_indent = len(match.group(1))
        run_value = match.group(2).strip()
        if run_value in {"|", "|-", "|+", ">", ">-", ">+"}:
            block_lines = []
            index += 1
            while index < len(workflow_lines):
                line = workflow_lines[index]
                line_indent = len(line) - len(line.lstrip())
                if line.strip() and line_indent <= run_indent:
                    break
                block_lines.append(line)
                index += 1
            run_blocks.append("\n".join(block_lines))
        else:
            run_blocks.append(run_value)
            index += 1

    assert run_blocks
    assert all(
        re.search(r"\$\{\{\s*github\.event\.", block, re.IGNORECASE) is None
        for block in run_blocks
    )

    stage1_start = workflow_lines.index(
        "      - name: Stage 1 - Gemini preprocessing"
    )
    stage1_end = next(
        (
            i
            for i in range(stage1_start + 1, len(workflow_lines))
            if workflow_lines[i].startswith("      - name:")
        ),
        len(workflow_lines),
    )
    stage1_step = "\n".join(workflow_lines[stage1_start:stage1_end])
    env_start = re.search(r"(?m)^\s+env:\s*$", stage1_step)
    run_start = re.search(r"(?m)^\s+run:", stage1_step)

    assert env_start is not None
    assert run_start is not None
    env_block = stage1_step[env_start.end() : run_start.start()]
    assert re.search(
        r"(?m)^\s+INPUT_DOCUMENT:\s*\$\{\{\s*inputs\.input_document\b",
        env_block,
    )
    assert '--input "$INPUT_DOCUMENT"' in stage1_step
