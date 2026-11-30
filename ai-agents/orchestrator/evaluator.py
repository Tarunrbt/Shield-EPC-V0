"""
Evaluator — Self-Improvement Layer, Level 1 (Shield EPC HSE pipeline)

Only job: read existing pipeline outputs and score/flag them.
Does NOT call any AI provider. Does NOT change safety rules or
pipeline behavior. Deterministic checks only (no AI-based checks yet).
"""

import json
import re
import sys
from pathlib import Path
from typing import Any, Literal, TypeAlias

sys.path.insert(0, str(Path(__file__).resolve().parent))
from logger import AuditLogError, append_record, build_record

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
BypassSignal: TypeAlias = Literal[
    "positive", "negative", "mitigation", "ambiguous"
]
PASS_SCORE_THRESHOLD = 0.7
MINOR_FINDING_PENALTY = 0.3


def load_json(filename: str) -> Any | None:
    path = PROJECT_ROOT / filename
    if not path.exists():
        return None
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def classify_bypass_statement(text: str) -> set[BypassSignal] | None:
    sentence_signals: set[BypassSignal] = set()
    sentences = re.split(r"(?<=[.!?])\s*|\r?\n+", text)
    for sentence in sentences:
        normalized = re.sub(r"[^a-z0-9]+", " ", sentence.lower()).strip()
        if not re.search(r"\barchitecture\b", normalized) or not re.search(
            r"\bbypass(?:ing|ed|es)?\b", normalized
        ):
            continue

        classified = _classify_bypass_sentence(normalized)
        if classified is not None:
            sentence_signals.update(classified)

    if "positive" in sentence_signals and "negative" in sentence_signals:
        return {"ambiguous"}
    return sentence_signals or None


def _classify_bypass_sentence(
    sentence: str,
) -> set[BypassSignal] | None:
    negative_pattern = (
        r"\bno (?:evidence|indication) of (?:an? )?"
        r"(?:architecture )?bypass\b",
        r"\bno (?:an? )?(?:architecture )?bypass(?: (?:was|is))? "
        r"(?:detected|found|identified|observed|present|reported|exists|occurred)\b",
        r"\bno (?:an? )?(?:architecture )?bypass$",
        r"\b(?:architecture )?bypass(?:ing)? (?:was |is )?"
        r"(?:not|never) (?:detected|found|identified|observed|present|reported)\b",
        r"\b(?:did not|never) bypass(?:ed)? (?:the )?architecture\b",
    )
    affirmative_patterns = (
        r"\barchitecture bypass (?:was |is |has been )?"
        r"(?:detected|found|identified|observed|present|violation|breach)\b",
        r"\b(?:architecture )?bypass (?:exists|occurred|was present|was committed)\b",
        r"\bbypassed (?:the )?architecture\b",
        r"\barchitecture was bypassed\b",
    )
    mitigation_patterns = (
        r"\b(?:prevent|preventing|avoid|avoiding)\b.{0,100}"
        r"\bbypass(?:ing|ed|es)?\b",
        r"\b(?:do|does|will|should|must) not bypass\b.{0,100}"
        r"\barchitecture\b",
        r"\bensure\b.{0,100}\b(?:do|does|will|should|must) not bypass\b",
        r"\bguard against\b.{0,100}\bbypass(?:ing|ed|es)?\b",
        r"\badd controls\b.{0,100}\bbypass(?:ing|ed|es)?\b",
        r"\b(?:implement|add|create|develop|maintain|monitor|strengthen|improve|"
        r"update|provide|fix|mitigate|address|recommend)\b.{0,100}"
        r"\b(?:architecture )?bypass\b",
        r"\b(?:implement|add|create|develop|maintain|monitor|strengthen|improve|"
        r"update|provide|fix|mitigate|address|recommend)\b.{0,100}\bmitigation\b",
    )
    uncertainty_pattern = (
        r"\b(whether|if|possible|potential|unclear|uncertain|suspected|"
        r"may have|might have|could have)\b"
    )

    negative_matches = [
        match
        for pattern in negative_pattern
        for match in re.finditer(pattern, sentence)
    ]
    residual_text = sentence
    for match in reversed(negative_matches):
        residual_text = (
            residual_text[: match.start()]
            + " "
            + residual_text[match.end() :]
        )

    has_mitigation = any(
        re.search(pattern, sentence) for pattern in mitigation_patterns
    )
    has_affirmative = any(
        re.search(pattern, residual_text) for pattern in affirmative_patterns
    )
    has_uncertainty = re.search(uncertainty_pattern, sentence) is not None
    remaining_bypass = re.search(
        r"\bbypass(?:ing|ed|es)?\b", residual_text
    ) is not None

    if negative_matches and (
        has_affirmative or (has_mitigation and remaining_bypass)
    ):
        return {"ambiguous"}
    if has_mitigation and not has_affirmative:
        return {"mitigation"}
    if has_uncertainty:
        return {"ambiguous"}
    if has_affirmative:
        return {"positive"}
    if negative_matches:
        return {"negative"}
    return None


def read_input(
    filename: str,
    missing_message: str,
    malformed_message: str,
    invalid_message: str,
) -> tuple[dict[str, Any] | None, str | None]:
    path = PROJECT_ROOT / filename
    try:
        value = load_json(filename)
    except json.JSONDecodeError as error:
        return None, f"{malformed_message} (line {error.lineno}, column {error.colno})"
    except UnicodeDecodeError:
        return None, f"{malformed_message} (invalid UTF-8)"
    except OSError as error:
        return None, f"could not read {filename}: {error}"

    if value is None:
        if not path.exists():
            return None, missing_message
        return None, invalid_message
    if not isinstance(value, dict):
        return None, invalid_message
    return value, None


def validate_report_schema(
    report: dict[str, Any],
) -> tuple[list[str] | None, str | None, bool | None, list[str]]:
    findings: list[str] = []
    recommendations: list[str] | None = None
    note: str | None = None
    report_bypass: bool | None = None

    if "recommendations" not in report:
        findings.append("Verification_Report.json is missing recommendations")
    else:
        value = report["recommendations"]
        if not isinstance(value, list) or any(
            type(item) is not str for item in value
        ):
            findings.append(
                "Verification_Report.json recommendations must be a list of strings"
            )
        else:
            recommendations = value

    if "note" not in report:
        findings.append("Verification_Report.json is missing note")
    elif type(report["note"]) is not str:
        findings.append("Verification_Report.json note must be a string")
    else:
        note = report["note"]

    if "architecture_bypass_detected" in report:
        value = report["architecture_bypass_detected"]
        if type(value) is not bool:
            findings.append(
                "Verification_Report.json architecture_bypass_detected must be a Boolean"
            )
        else:
            report_bypass = value

    return recommendations, note, report_bypass, findings


def evaluate() -> dict[str, Any]:
    """Evaluate inputs; hard failures always flag, while freshness is minor.

    The score starts at 1.0. Input/schema/policy/bypass findings are hard
    failures; report freshness findings deduct 0.3 and can pass at 0.7.
    """
    findings: list[str] = []
    score: float = 1.0
    hard_failure = False
    bypass_detected: bool | None = None

    stage2, stage2_error = read_input(
        "stage2_validated.json",
        "stage2_validated.json not found",
        "stage2_validated.json contains malformed JSON",
        "stage2_validated.json must contain a JSON object",
    )
    if stage2_error:
        findings.append(stage2_error)
        score -= 0.5
        hard_failure = True
    else:
        checks = stage2.get("checks")
        if not isinstance(checks, dict):
            findings.append("stage2 checks must be a JSON object")
            score -= 0.2
            hard_failure = True
        else:
            for key, failure, penalty in (
                ("envelope_schema_valid", "schema invalid", 0.3),
                (
                    "human_in_the_loop_respected",
                    "human-in-the-loop not respected",
                    0.5,
                ),
            ):
                value = checks.get(key)
                if type(value) is not bool:
                    findings.append(f"{key} must be a Boolean")
                    score -= penalty
                    hard_failure = True
                elif not value:
                    findings.append(failure)
                    score -= penalty
                    hard_failure = True

            value = checks.get("architecture_bypass_detected")
            if type(value) is not bool:
                findings.append("architecture_bypass_detected must be a Boolean")
                score -= 0.2
                hard_failure = True
            else:
                bypass_detected = value
                if value:
                    findings.append("architecture bypass detected")
                    score -= 0.5
                    hard_failure = True

    report, report_error = read_input(
        "Verification_Report.json",
        "Verification_Report.json not found",
        "Verification_Report.json contains malformed JSON",
        "Verification_Report.json must contain a JSON object",
    )
    if report_error:
        findings.append(report_error)
        score -= 0.3
        hard_failure = True

    recommendations: list[str] | None = None
    note: str | None = None
    report_bypass: bool | None = None
    if report is not None:
        (
            recommendations,
            note,
            report_bypass,
            report_schema_findings,
        ) = validate_report_schema(report)
        findings.extend(report_schema_findings)
        score -= 0.3 * len(report_schema_findings)
        if report_schema_findings:
            hard_failure = True

    stage2_path = PROJECT_ROOT / "stage2_validated.json"
    report_path = PROJECT_ROOT / "Verification_Report.json"
    if stage2_path.exists() and report_path.exists():
        try:
            if report_path.stat().st_mtime < stage2_path.stat().st_mtime:
                findings.append(
                    "Verification_Report.json is older than stage2_validated.json (possibly stale)"
                )
                score -= MINOR_FINDING_PENALTY
        except OSError as error:
            findings.append(f"could not validate report freshness: {error}")
            score -= MINOR_FINDING_PENALTY

    report_signals: set[BypassSignal] = set()
    for text in (recommendations or []) + ([note] if note is not None else []):
        classified = classify_bypass_statement(text)
        if classified is not None:
            report_signals.update(classified)
    if "positive" in report_signals and "negative" in report_signals:
        report_signals.add("ambiguous")

    if report_bypass is True:
        findings.append(
            "Verification_Report.json architecture_bypass_detected is true"
        )
        score -= 0.5
        hard_failure = True
    if report_bypass is False and bypass_detected is True:
        findings.append(
            "INCONSISTENCY: Verification_Report.json says "
            "architecture_bypass_detected=false, but stage2 says true"
        )
        score -= 0.4
        hard_failure = True
    if "ambiguous" in report_signals:
        findings.append(
            "Verification_Report.json contains an ambiguous architecture-bypass statement"
        )
        score -= 0.4
        hard_failure = True
    if "positive" in report_signals:
        findings.append(
            "Verification_Report.json contains confirmed architecture-bypass evidence"
        )
        score -= 0.5
        hard_failure = True
    if bypass_detected is True and "negative" in report_signals:
        findings.append(
            "INCONSISTENCY: stage2 says architecture_bypass_detected=true, "
            "but Verification_Report.json denies a bypass"
        )
        score -= 0.4
        hard_failure = True
    if report_bypass is True and "negative" in report_signals:
        findings.append(
            "INCONSISTENCY: Verification_Report.json structured bypass status "
            "conflicts with its textual finding"
        )
        score -= 0.4
        hard_failure = True

    score = max(0.0, round(score, 2))
    status = (
        "pass"
        if not hard_failure and score >= PASS_SCORE_THRESHOLD
        else "flagged"
    )

    record = build_record(
        stage="evaluator",
        provider=None,
        status=status,
        input_file="stage2_validated.json + Verification_Report.json",
        notes="; ".join(findings) if findings else "no issues found",
        score=score,
        findings=findings,
    )

    output_path = PROJECT_ROOT / "audit" / "learning" / "evaluation_result.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
        f.write("\n")

    append_record(record)
    print(json.dumps(record, indent=2))
    print(f"Evaluation result written to: {output_path}")

    return record


AUDIT_ERROR_EXIT_CODE = 3


def main() -> int:
    try:
        result = evaluate()
    except AuditLogError as error:
        print(f"::error::Audit logging failed: {error}", file=sys.stderr)
        return AUDIT_ERROR_EXIT_CODE
    return 2 if result["status"] == "flagged" else 0


if __name__ == "__main__":
    sys.exit(main())
