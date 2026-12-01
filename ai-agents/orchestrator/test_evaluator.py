import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evaluator


def valid_stage2(**check_overrides):
    checks = {
        "envelope_schema_valid": True,
        "human_in_the_loop_respected": True,
        "architecture_bypass_detected": False,
    }
    checks.update(check_overrides)
    return {"checks": checks}


def valid_report(
    recommendations=None, note="No architecture bypass detected."
):
    return {
        "recommendations": recommendations or [],
        "note": note,
    }


def fake_build_record(**kwargs):
    record = {
        "run_id": "test-run",
        "timestamp": "2026-01-01T00:00:00+0000",
        "stage": kwargs.get("stage"),
        "provider": kwargs.get("provider"),
        "input_file": kwargs.get("input_file"),
        "output_file": kwargs.get("output_file"),
        "status": kwargs.get("status"),
        "duration_seconds": kwargs.get("duration_seconds"),
        "error": kwargs.get("error"),
        "notes": kwargs.get("notes"),
    }
    if "score" in kwargs:
        record["score"] = kwargs["score"]
    if "findings" in kwargs:
        record["findings"] = list(kwargs["findings"])
    return record


def patch_audit(monkeypatch):
    monkeypatch.setattr(evaluator, "build_record", fake_build_record)
    monkeypatch.setattr(evaluator, "append_record", lambda record: None)


def run_evaluator(monkeypatch, tmp_path, stage2=None, report=None):
    monkeypatch.setattr(evaluator, "PROJECT_ROOT", tmp_path)
    patch_audit(monkeypatch)
    if stage2 is not None:
        (tmp_path / "stage2_validated.json").write_text(
            json.dumps(stage2), encoding="utf-8"
        )
    if report is not None:
        (tmp_path / "Verification_Report.json").write_text(
            json.dumps(report), encoding="utf-8"
        )
    if stage2 is not None and report is not None:
        stage2_mtime = (tmp_path / "stage2_validated.json").stat().st_mtime
        os.utime(
            tmp_path / "Verification_Report.json",
            (stage2_mtime + 2, stage2_mtime + 2),
        )
    return evaluator.evaluate()


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        (
            "Prevent agents from bypassing the frozen architecture.",
            {"mitigation"},
        ),
        ("Avoid bypassing the architecture.", {"mitigation"}),
        ("Do not bypass the architecture.", {"mitigation"}),
        ("Ensure agents do not bypass the architecture.", {"mitigation"}),
        ("Guard against architecture bypass.", {"mitigation"}),
        (
            "Add controls to prevent potential architecture bypass.",
            {"mitigation"},
        ),
        ("No architecture bypass detected.", {"negative"}),
        ("No architecture bypass was detected.", {"negative"}),
        ("An architecture bypass was detected.", {"positive"}),
        ("The agent bypassed the architecture.", {"positive"}),
        ("The architecture was bypassed.", {"positive"}),
        ("The agent did not bypass the architecture.", {"negative"}),
        ("The agent never bypassed the architecture.", {"negative"}),
        (
            "Verify the controls if the architecture bypass check is skipped.",
            {"ambiguous"},
        ),
        ("Architecture bypass is possible.", {"ambiguous"}),
        (
            "Review whether an architecture bypass occurred.",
            {"ambiguous"},
        ),
        ("A potential architecture bypass occurred.", {"ambiguous"}),
        ("If an architecture bypass occurred, investigate.", {"ambiguous"}),
        ("Close the bypass valve before maintenance.", None),
        ("Permit bypass is prohibited.", None),
        ("Interlock bypass is not permitted.", None),
        (
            "No architecture bypass detected, but fix architecture bypass.",
            {"ambiguous"},
        ),
        (
            "No architecture bypass detected, but an architecture bypass occurred.",
            {"ambiguous"},
        ),
        (
            "Bypass valve is closed. Architecture is frozen.",
            None,
        ),
        ("Bypass valve is closed.Architecture is frozen.", None),
        ("The architecture was reviewed.", None),
        ("Architecture bypass policies are documented.", None),
    ],
)
def test_bypass_classifier_sentence_contract(statement, expected):
    assert evaluator.classify_bypass_statement(statement) == expected


@pytest.mark.parametrize(
    ("key", "invalid_value"),
    [
        ("envelope_schema_valid", "false"),
        ("human_in_the_loop_respected", 1),
        ("architecture_bypass_detected", None),
    ],
)
def test_check_values_must_be_booleans(
    monkeypatch, tmp_path, key, invalid_value
):
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        valid_stage2(**{key: invalid_value}),
        valid_report(),
    )

    assert f"{key} must be a Boolean" in result["findings"]
    assert result["status"] == "flagged"


def test_generic_mitigation_recommendation_is_not_proof(
    monkeypatch, tmp_path
):
    report = valid_report(
        ["Implement architecture bypass mitigation strategy."]
    )
    report["architecture_bypass_detected"] = False
    result = run_evaluator(
        monkeypatch, tmp_path, valid_stage2(), report
    )

    assert result["findings"] == []
    assert result["status"] == "pass"


def test_positive_report_text_is_not_double_counted_against_stage2(
    monkeypatch, tmp_path
):
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        valid_stage2(),
        valid_report(note="An architecture bypass violation was detected."),
    )

    evidence_finding = (
        "Verification_Report.json contains confirmed architecture-bypass evidence"
    )
    assert result["findings"] == [evidence_finding]
    assert result["score"] == 0.5


@pytest.mark.parametrize(
    "statement",
    [
        "The agent bypassed the architecture.",
        "The architecture was bypassed.",
    ],
)
def test_completed_bypass_actions_are_flagged(
    monkeypatch, tmp_path, statement
):
    result = run_evaluator(
        monkeypatch, tmp_path, valid_stage2(), valid_report(note=statement)
    )

    assert result["findings"] == [
        "Verification_Report.json contains confirmed architecture-bypass evidence"
    ]
    assert result["score"] == 0.5
    assert result["status"] == "flagged"


def test_positive_recommendation_and_negative_note_remain_flagged(
    monkeypatch, tmp_path
):
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        valid_stage2(),
        valid_report(
            recommendations=["An architecture bypass was detected."],
            note="No architecture bypass was detected.",
        ),
    )

    assert result["findings"] == [
        "Verification_Report.json contains an ambiguous architecture-bypass statement",
        "Verification_Report.json contains confirmed architecture-bypass evidence",
    ]
    assert result["score"] == 0.1
    assert result["status"] == "flagged"


def test_structured_true_always_flags_evaluation(monkeypatch, tmp_path):
    report = valid_report()
    report["architecture_bypass_detected"] = True
    result = run_evaluator(
        monkeypatch, tmp_path, valid_stage2(), report
    )

    assert any(
        "Verification_Report.json architecture_bypass_detected is true" == finding
        for finding in result["findings"]
    )
    assert any("INCONSISTENCY" in finding for finding in result["findings"])
    assert result["status"] == "flagged"


def test_structured_false_does_not_duplicate_positive_text_finding(
    monkeypatch, tmp_path
):
    report = valid_report(note="Architecture bypass was detected.")
    report["architecture_bypass_detected"] = False
    result = run_evaluator(
        monkeypatch, tmp_path, valid_stage2(), report
    )

    evidence_finding = (
        "Verification_Report.json contains confirmed architecture-bypass evidence"
    )
    assert result["findings"] == [evidence_finding]
    assert result["findings"].count(evidence_finding) == 1
    assert result["score"] == 0.5


def test_structured_false_conflicts_with_positive_stage2(
    monkeypatch, tmp_path
):
    report = valid_report()
    report["architecture_bypass_detected"] = False
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        valid_stage2(architecture_bypass_detected=True),
        report,
    )

    assert any("INCONSISTENCY" in finding for finding in result["findings"])


def test_stage2_true_with_mitigation_only_report_has_no_false_inconsistency(
    monkeypatch, tmp_path
):
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        valid_stage2(architecture_bypass_detected=True),
        valid_report(
            ["Implement architecture bypass mitigation."],
            note="",
        ),
    )

    assert "architecture bypass detected" in result["findings"]
    assert not any("INCONSISTENCY" in finding for finding in result["findings"])


@pytest.mark.parametrize("invalid_value", [None, "false", 1, []])
def test_structured_bypass_value_must_be_boolean(
    monkeypatch, tmp_path, invalid_value
):
    report = valid_report()
    report["architecture_bypass_detected"] = invalid_value
    result = run_evaluator(
        monkeypatch, tmp_path, valid_stage2(), report
    )

    assert (
        "Verification_Report.json architecture_bypass_detected must be a Boolean"
        in result["findings"]
    )
    assert result["status"] == "flagged"


def test_stage2_true_bypass_check_is_flagged(monkeypatch, tmp_path):
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        valid_stage2(architecture_bypass_detected=True),
        valid_report(note="An architecture bypass violation was detected."),
    )

    assert "architecture bypass detected" in result["findings"]
    assert result["status"] == "flagged"


@pytest.mark.parametrize(
    "statement",
    [
        "No architecture bypass detected.",
        "The architecture bypass was not detected.",
        "There is no evidence of an architecture bypass.",
        "The agent never bypassed the architecture.",
    ],
)
def test_negated_bypass_statements_do_not_trigger(monkeypatch, tmp_path, statement):
    result = run_evaluator(
        monkeypatch, tmp_path, valid_stage2(), valid_report(note=statement)
    )

    assert result["findings"] == []
    assert result["status"] == "pass"


def test_ambiguous_bypass_statement_is_flagged(monkeypatch, tmp_path):
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        valid_stage2(),
        valid_report(note="Review whether an architecture bypass occurred."),
    )

    assert any("ambiguous" in finding for finding in result["findings"])
    assert result["status"] == "flagged"


def test_contradictory_bypass_statement_is_not_treated_as_a_negation(
    monkeypatch, tmp_path
):
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        valid_stage2(),
        valid_report(
            note="No architecture bypass detected, but fix architecture bypass."
        ),
    )

    assert any("ambiguous" in finding for finding in result["findings"])
    assert result["status"] == "flagged"


def test_classifier_does_not_combine_terms_across_sentences():
    statement = "Bypass valve is closed. Architecture is frozen."

    assert evaluator.classify_bypass_statement(statement) is None


@pytest.mark.parametrize(
    ("filename", "contents", "expected_finding"),
    [
        (
            "stage2_validated.json",
            "{",
            "stage2_validated.json contains malformed JSON",
        ),
        (
            "Verification_Report.json",
            "{",
            "Verification_Report.json contains malformed JSON",
        ),
        (
            "stage2_validated.json",
            "[]",
            "stage2_validated.json must contain a JSON object",
        ),
        (
            "Verification_Report.json",
            "[]",
            "Verification_Report.json must contain a JSON object",
        ),
    ],
)
def test_malformed_and_non_object_inputs_are_flagged(
    monkeypatch, tmp_path, filename, contents, expected_finding
):
    monkeypatch.setattr(evaluator, "PROJECT_ROOT", tmp_path)
    patch_audit(monkeypatch)
    (tmp_path / "stage2_validated.json").write_text(
        json.dumps(valid_stage2()), encoding="utf-8"
    )
    (tmp_path / "Verification_Report.json").write_text(
        json.dumps(valid_report()), encoding="utf-8"
    )
    (tmp_path / filename).write_text(contents, encoding="utf-8")

    result = evaluator.evaluate()

    assert any(
        finding.startswith(expected_finding) for finding in result["findings"]
    )


def test_missing_stage2_is_flagged(monkeypatch, tmp_path):
    result = run_evaluator(
        monkeypatch, tmp_path, stage2=None, report=valid_report()
    )

    assert "stage2_validated.json not found" in result["findings"]


def test_stage2_checks_object_missing_is_flagged(monkeypatch, tmp_path):
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        {"stage": "validate"},
        valid_report(),
    )

    assert "stage2 checks must be a JSON object" in result["findings"]


def test_stage2_bypass_field_missing_is_flagged(monkeypatch, tmp_path):
    stage2 = valid_stage2()
    del stage2["checks"]["architecture_bypass_detected"]
    result = run_evaluator(
        monkeypatch, tmp_path, stage2, valid_report()
    )

    assert "architecture_bypass_detected must be a Boolean" in result["findings"]


def test_positive_report_text_survives_missing_stage2(monkeypatch, tmp_path):
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        stage2=None,
        report=valid_report(note="An architecture bypass was detected."),
    )

    assert "stage2_validated.json not found" in result["findings"]
    assert any("confirmed architecture-bypass evidence" in f for f in result["findings"])


def test_structured_true_survives_missing_stage2(monkeypatch, tmp_path):
    report = valid_report()
    report["architecture_bypass_detected"] = True
    result = run_evaluator(
        monkeypatch, tmp_path, stage2=None, report=report
    )

    assert "stage2_validated.json not found" in result["findings"]
    assert (
        "Verification_Report.json architecture_bypass_detected is true"
        in result["findings"]
    )


def test_evaluation_artifact_preserves_final_audit_metrics(
    monkeypatch, tmp_path
):
    result = run_evaluator(
        monkeypatch,
        tmp_path,
        valid_stage2(),
        valid_report(note="An architecture bypass was detected."),
    )
    artifact_path = tmp_path / "audit" / "learning" / "evaluation_result.json"
    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))

    assert artifact["score"] == result["score"]
    assert artifact["findings"] == result["findings"]


def test_audit_failure_preserves_artifact_and_returns_distinct_exit_code(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(evaluator, "PROJECT_ROOT", tmp_path)
    stage2_path = tmp_path / "stage2_validated.json"
    report_path = tmp_path / "Verification_Report.json"
    stage2_path.write_text(json.dumps(valid_stage2()), encoding="utf-8")
    report_path.write_text(json.dumps(valid_report()), encoding="utf-8")
    os.utime(
        report_path,
        (stage2_path.stat().st_mtime + 2, stage2_path.stat().st_mtime + 2),
    )

    def fail_append(record):
        raise evaluator.AuditLogError("audit storage unavailable")

    monkeypatch.setattr(evaluator, "append_record", fail_append)

    exit_code = evaluator.main()

    artifact_path = tmp_path / "audit" / "learning" / "evaluation_result.json"
    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    assert exit_code == evaluator.AUDIT_ERROR_EXIT_CODE
    assert exit_code not in (0, 2)
    assert artifact["status"] == "pass"
    assert artifact["score"] == 1.0
    assert capsys.readouterr().err.startswith(
        "::error::Audit logging failed: audit storage unavailable"
    )


@pytest.mark.parametrize(
    ("stage2_contents", "expected_stage2_finding"),
    [
        (
            "{",
            "stage2_validated.json contains malformed JSON",
        ),
        (
            "[]",
            "stage2_validated.json must contain a JSON object",
        ),
    ],
)
def test_positive_report_text_survives_invalid_stage2(
    monkeypatch, tmp_path, stage2_contents, expected_stage2_finding
):
    monkeypatch.setattr(evaluator, "PROJECT_ROOT", tmp_path)
    patch_audit(monkeypatch)
    (tmp_path / "stage2_validated.json").write_text(
        stage2_contents, encoding="utf-8"
    )
    (tmp_path / "Verification_Report.json").write_text(
        json.dumps(valid_report(note="An architecture bypass was detected.")),
        encoding="utf-8",
    )

    result = evaluator.evaluate()

    assert any(
        finding.startswith(expected_stage2_finding)
        for finding in result["findings"]
    )
    assert any(
        "confirmed architecture-bypass evidence" in f
        for f in result["findings"]
    )


@pytest.mark.parametrize("stage2_contents", ["{", "[]"])
def test_structured_true_survives_invalid_stage2(
    monkeypatch, tmp_path, stage2_contents
):
    monkeypatch.setattr(evaluator, "PROJECT_ROOT", tmp_path)
    patch_audit(monkeypatch)
    (tmp_path / "stage2_validated.json").write_text(
        stage2_contents, encoding="utf-8"
    )
    report = valid_report()
    report["architecture_bypass_detected"] = True
    (tmp_path / "Verification_Report.json").write_text(
        json.dumps(report), encoding="utf-8"
    )

    result = evaluator.evaluate()

    assert any(
        finding.startswith("stage2_validated.json")
        for finding in result["findings"]
    )
    assert (
        "Verification_Report.json architecture_bypass_detected is true"
        in result["findings"]
    )


def test_utf8_bom_json_inputs_are_loaded(monkeypatch, tmp_path):
    monkeypatch.setattr(evaluator, "PROJECT_ROOT", tmp_path)
    patch_audit(monkeypatch)
    stage2_path = tmp_path / "stage2_validated.json"
    report_path = tmp_path / "Verification_Report.json"
    stage2_path.write_bytes(
        b"\xef\xbb\xbf" + json.dumps(valid_stage2()).encode("utf-8")
    )
    report_path.write_bytes(
        b"\xef\xbb\xbf" + json.dumps(valid_report()).encode("utf-8")
    )
    os.utime(
        report_path,
        (stage2_path.stat().st_mtime + 2, stage2_path.stat().st_mtime + 2),
    )

    result = evaluator.evaluate()

    assert result["findings"] == []


def test_utf8_bom_prefixed_malformed_json_is_reported(monkeypatch, tmp_path):
    monkeypatch.setattr(evaluator, "PROJECT_ROOT", tmp_path)
    patch_audit(monkeypatch)
    (tmp_path / "stage2_validated.json").write_bytes(b"\xef\xbb\xbf{")
    (tmp_path / "Verification_Report.json").write_text(
        json.dumps(valid_report()), encoding="utf-8"
    )

    result = evaluator.evaluate()

    assert any(
        finding.startswith(
            "stage2_validated.json contains malformed JSON"
        )
        for finding in result["findings"]
    )
    assert result["status"] == "flagged"


@pytest.mark.parametrize(
    ("field", "bad_value", "expected_finding"),
    [
        (
            "recommendations",
            None,
            "recommendations must be a list of strings",
        ),
        (
            "recommendations",
            7,
            "recommendations must be a list of strings",
        ),
        (
            "recommendations",
            "not a list",
            "recommendations must be a list of strings",
        ),
        (
            "recommendations",
            ["valid", 7],
            "recommendations must be a list of strings",
        ),
        ("note", None, "note must be a string"),
        ("note", 7, "note must be a string"),
        ("note", {"summary": "text"}, "note must be a string"),
    ],
)
def test_report_fields_reject_invalid_types(
    monkeypatch, tmp_path, field, bad_value, expected_finding
):
    report = valid_report()
    report[field] = bad_value
    result = run_evaluator(
        monkeypatch, tmp_path, valid_stage2(), report
    )

    assert any(expected_finding in finding for finding in result["findings"])
    assert result["status"] == "flagged"


@pytest.mark.parametrize("field", ["recommendations", "note"])
def test_report_fields_are_required(monkeypatch, tmp_path, field):
    report = valid_report()
    del report[field]
    result = run_evaluator(
        monkeypatch, tmp_path, valid_stage2(), report
    )

    assert any(f"missing {field}" in finding for finding in result["findings"])
    assert result["status"] == "flagged"


@pytest.mark.parametrize(
    ("missing_filename", "expected_finding"),
    [
        (
            "stage2_validated.json",
            "stage2_validated.json not found",
        ),
        (
            "Verification_Report.json",
            "Verification_Report.json not found",
        ),
    ],
)
def test_missing_inputs_are_flagged(
    monkeypatch, tmp_path, missing_filename, expected_finding
):
    stage2 = (
        None
        if missing_filename == "stage2_validated.json"
        else valid_stage2()
    )
    report = (
        None
        if missing_filename == "Verification_Report.json"
        else valid_report()
    )

    result = run_evaluator(monkeypatch, tmp_path, stage2, report)

    assert expected_finding in result["findings"]


def test_stale_report_is_minor_and_artifact_shape_is_preserved(
    monkeypatch, tmp_path
):
    run_evaluator(monkeypatch, tmp_path, valid_stage2(), valid_report())
    report_path = tmp_path / "Verification_Report.json"
    stage2_path = tmp_path / "stage2_validated.json"
    os.utime(report_path, (stage2_path.stat().st_mtime - 2,) * 2)

    result = evaluator.evaluate()

    assert any("possibly stale" in finding for finding in result["findings"])
    assert result["status"] == "pass"
    assert result["score"] == 0.7
    artifact = json.loads(
        (tmp_path / "audit" / "learning" / "evaluation_result.json").read_text(
            encoding="utf-8"
        )
    )
    assert set(artifact) == {
        "run_id",
        "timestamp",
        "stage",
        "provider",
        "input_file",
        "output_file",
        "status",
        "duration_seconds",
        "error",
        "notes",
        "score",
        "findings",
    }
    assert result["stage"] == "evaluator"
    assert (
        result["input_file"]
        == "stage2_validated.json + Verification_Report.json"
    )


def test_cli_exit_codes_remain_compatible(tmp_path):
    project_root = tmp_path
    orchestrator_dir = project_root / "ai-agents" / "orchestrator"
    orchestrator_dir.mkdir(parents=True)
    source_dir = Path(__file__).resolve().parent
    shutil.copyfile(source_dir / "evaluator.py", orchestrator_dir / "evaluator.py")
    shutil.copyfile(source_dir / "logger.py", orchestrator_dir / "logger.py")

    stage2_path = project_root / "stage2_validated.json"
    report_path = project_root / "Verification_Report.json"
    stage2_path.write_text(json.dumps(valid_stage2()), encoding="utf-8")
    report_path.write_text(json.dumps(valid_report()), encoding="utf-8")
    stage2_mtime = stage2_path.stat().st_mtime
    os.utime(report_path, (stage2_mtime + 2, stage2_mtime + 2))
    command = [sys.executable, str(orchestrator_dir / "evaluator.py")]

    passing_run = subprocess.run(command, capture_output=True, text=True)
    assert passing_run.returncode == 0

    os.utime(report_path, (stage2_mtime - 2, stage2_mtime - 2))
    stale_run = subprocess.run(command, capture_output=True, text=True)
    assert stale_run.returncode == 0

    stage2_path.write_text(
        json.dumps(valid_stage2(envelope_schema_valid=False)),
        encoding="utf-8",
    )
    flagged_run = subprocess.run(command, capture_output=True, text=True)
    assert flagged_run.returncode == 2
