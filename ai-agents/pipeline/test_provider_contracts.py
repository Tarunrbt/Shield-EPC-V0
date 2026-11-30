from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

PIPELINE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPELINE_DIR))


def _load_module(module_name: str, module_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {module_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def gemini_preprocess(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    google = ModuleType("google")
    genai = ModuleType("google.genai")
    types = ModuleType("google.genai.types")
    errors = ModuleType("google.genai.errors")
    errors.APIError = type("APIError", (Exception,), {})
    genai.types = types
    google.genai = genai
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.genai", genai)
    monkeypatch.setitem(sys.modules, "google.genai.types", types)
    monkeypatch.setitem(sys.modules, "google.genai.errors", errors)
    return _load_module(
        "gemini_preprocess_contract_test",
        PIPELINE_DIR / "gemini_preprocess.py",
    )


@pytest.fixture
def deepseek_validate(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    openai = ModuleType("openai")
    openai.OpenAI = type("OpenAI", (), {})
    monkeypatch.setitem(sys.modules, "openai", openai)
    return _load_module(
        "deepseek_validate_contract_test",
        PIPELINE_DIR / "deepseek_validate.py",
    )


def _valid_gemini_output() -> dict[str, object]:
    return {
        "title": "Input title",
        "summary": "Input summary",
        "sections": [{"heading": "Section", "content": "Content"}],
        "key_points": ["Point"],
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("title", ""),
        ("title", "  "),
        ("title", None),
        ("title", 42),
        ("summary", ""),
        ("summary", "  "),
        ("summary", None),
        ("summary", 42),
    ],
)
def test_gemini_output_requires_nonempty_title_and_summary(
    gemini_preprocess: ModuleType, field: str, value: object
) -> None:
    output = _valid_gemini_output()
    output[field] = value

    with pytest.raises(TypeError, match=f"'{field}' must be a non-empty string"):
        gemini_preprocess.validate_output(output)


def test_gemini_output_accepts_nonempty_title_and_summary(
    gemini_preprocess: ModuleType,
) -> None:
    output = _valid_gemini_output()

    assert gemini_preprocess.validate_output(output) == output


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("sections", ["not an object"]),
        ("sections", [{"heading": 42, "content": "Content"}]),
        ("sections", [{"heading": "Heading", "content": None}]),
        ("sections", [{"heading": "Heading"}]),
        ("key_points", [42]),
    ],
)
def test_gemini_output_rejects_malformed_nested_field_types(
    gemini_preprocess: ModuleType, field: str, value: object
) -> None:
    output = _valid_gemini_output()
    output[field] = value

    with pytest.raises(TypeError):
        gemini_preprocess.validate_output(output)


@pytest.mark.parametrize(
    "response",
    [
        [],
        None,
        {"human_in_the_loop_respected": True},
        {
            "human_in_the_loop_respected": True,
            "architecture_bypass_detected": "false",
            "envelope_schema_valid": True,
        },
        {
            "human_in_the_loop_respected": True,
            "architecture_bypass_detected": False,
            "envelope_schema_valid": 1,
        },
    ],
)
def test_deepseek_response_rejects_missing_nonobject_or_nonboolean_fields(
    deepseek_validate: ModuleType, response: object
) -> None:
    with pytest.raises(ValueError):
        deepseek_validate.validate_deepseek_response(response)


def test_deepseek_response_returns_strict_boolean_checks_and_string_notes(
    deepseek_validate: ModuleType,
) -> None:
    response = {
        "human_in_the_loop_respected": True,
        "architecture_bypass_detected": False,
        "envelope_schema_valid": True,
        "notes": "Checks completed.",
    }

    assert deepseek_validate.validate_deepseek_response(response) == (
        {
            "human_in_the_loop_respected": True,
            "architecture_bypass_detected": False,
            "envelope_schema_valid": True,
        },
        "Checks completed.",
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("human_in_the_loop_respected", "true"),
        ("architecture_bypass_detected", 0),
        ("envelope_schema_valid", None),
    ],
)
def test_deepseek_response_rejects_nonboolean_check_values(
    deepseek_validate: ModuleType, field: str, value: object
) -> None:
    response = {
        "human_in_the_loop_respected": True,
        "architecture_bypass_detected": False,
        "envelope_schema_valid": True,
        "notes": "",
    }
    response[field] = value

    with pytest.raises(ValueError, match=f"'{field}' must be a Boolean"):
        deepseek_validate.validate_deepseek_response(response)


def test_deepseek_response_requires_notes(
    deepseek_validate: ModuleType,
) -> None:
    response = {
        "human_in_the_loop_respected": True,
        "architecture_bypass_detected": False,
        "envelope_schema_valid": True,
    }

    with pytest.raises(ValueError, match="missing 'notes'"):
        deepseek_validate.validate_deepseek_response(response)


def test_deepseek_response_rejects_nonstring_notes(
    deepseek_validate: ModuleType,
) -> None:
    response = {
        "human_in_the_loop_respected": True,
        "architecture_bypass_detected": False,
        "envelope_schema_valid": True,
        "notes": None,
    }

    with pytest.raises(ValueError, match="notes.*must be a string"):
        deepseek_validate.validate_deepseek_response(response)
