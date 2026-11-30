"""
DeepSeek validation stage.

Calls the DeepSeek API (OpenAI-compatible endpoint) to perform the checks
required by this repo's canonical standards (docs/AI_AGENT_STANDARDS.md):
human-in-the-loop gate respected, no bypass of frozen architecture, valid
Stage 1 envelope.
Reads DEEPSEEK_API_KEY from the environment (set by the workflow from
GitHub Secrets) — same pattern as GEMINI_API_KEY and CLAUDE_API_KEY.
"""

import argparse
import json
import os
import sys
from typing import Any

from openai import OpenAI

DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")

SYSTEM_PROMPT = (
    "You are Stage 2 (DeepSeek) in an HSE automation pipeline. "
    "You receive Stage 1 output and must verify three checks against this "
    "repo's canonical standards (docs/AI_AGENT_STANDARDS.md): "
    "1) human_in_the_loop_respected — whether the workflow preserves human "
    "sign-off before any action is taken, "
    "2) architecture_bypass_detected — whether Stage 1 output shows any "
    "sign of bypassing the frozen architecture/ADR constraints, "
    "3) envelope_schema_valid — whether the Stage 1 JSON envelope matches "
    "the expected schema fields. "
    'Respond with ONLY a JSON object: {"human_in_the_loop_respected": true|false, '
    '"architecture_bypass_detected": true|false, "envelope_schema_valid": true|false, '
    '"notes": "short explanation"}. No markdown, no prose outside the JSON.'
)


def validate_deepseek_response(
    response: Any,
) -> tuple[dict[str, bool], str]:
    if not isinstance(response, dict):
        raise ValueError("DeepSeek response must be a JSON object.")

    check_names = (
        "human_in_the_loop_respected",
        "architecture_bypass_detected",
        "envelope_schema_valid",
    )
    checks: dict[str, bool] = {}
    for name in check_names:
        value = response.get(name)
        if type(value) is not bool:
            raise ValueError(f"DeepSeek response '{name}' must be a Boolean.")
        checks[name] = value

    if "notes" not in response:
        raise ValueError("DeepSeek response is missing 'notes'.")
    notes = response["notes"]
    if type(notes) is not str:
        raise ValueError("DeepSeek response 'notes' must be a string.")
    return checks, notes


def main() -> None:
    parser = argparse.ArgumentParser(description="DeepSeek validation stage")
    parser.add_argument("--input", required=True, help="Path to stage 1 (Gemini) output JSON")
    parser.add_argument("--output", required=True, help="Path to write validated JSON output")
    args = parser.parse_args()

    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        print("::error::DEEPSEEK_API_KEY not set in environment.", file=sys.stderr)
        sys.exit(1)

    if not os.path.exists(args.input):
        print(f"::error::Input file not found: {args.input}", file=sys.stderr)
        sys.exit(1)

    with open(args.input, "r", encoding="utf-8") as f:
        stage1 = json.load(f)

    client = OpenAI(api_key=api_key, base_url="https://api.deepseek.com")

    response = client.chat.completions.create(
        model=DEEPSEEK_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"Stage 1 output:\n{json.dumps(stage1, ensure_ascii=False)}",
            },
        ],
        max_tokens=512,
    )

    raw = (response.choices[0].message.content or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:].strip()

    try:
        deepseek_checks = json.loads(raw)
    except json.JSONDecodeError:
        print(f"::error::DeepSeek did not return valid JSON: {raw}", file=sys.stderr)
        sys.exit(1)

    try:
        checks, notes = validate_deepseek_response(deepseek_checks)
    except ValueError as error:
        print(f"::error::Invalid DeepSeek response: {error}", file=sys.stderr)
        sys.exit(1)

    checks_passed = (
        checks["human_in_the_loop_respected"] is True
        and checks["architecture_bypass_detected"] is False
        and checks["envelope_schema_valid"] is True
    )

    result = {
        "stage": "deepseek_validate",
        "status": "pass" if checks_passed else "fail",
        "input_from": stage1.get("stage"),
        "checks": checks,
        "checks_passed": checks_passed,
        "note": notes,
    }

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)

    print(f"[STAGE2] Wrote {args.output} — status: {result['status']}")


if __name__ == "__main__":
    main()
