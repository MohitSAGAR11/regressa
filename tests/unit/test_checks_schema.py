"""json_schema, and finding JSON inside text."""

from typing import Any

import pytest
from checks_support import load_error, run_check

from regressa.checks import schema as schema_module
from regressa.checks.values import json_values

PERSON = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "ages": {"type": "array", "items": {"type": "integer"}}},
    "required": ["name"],
}


@pytest.mark.parametrize(
    "output",
    [
        {"name": "Ada", "ages": [1, 2]},
        '{"name": "Ada"}',
        'As noted in [1]:\n```json\n{"name": "Ada", "ages": [3]}\n```\nHope it helps {smile}',
    ],
)
def test_passes(output: Any) -> None:
    assert run_check("json_schema", PERSON, output).status == "passed"


def test_reports_the_first_problems_with_their_paths() -> None:
    detail = run_check("json_schema", PERSON, {"ages": ["x", 1, "y", "z"]}).detail
    assert detail.startswith("top level: 'name' is a required property; ages.0: 'x' is not of type 'integer'")
    assert detail.endswith("and 1 more")


@pytest.mark.parametrize("output", ["Sorry, I cannot.", '{"name": "Ada", "ages": [1, 2'])
def test_text_without_valid_json_fails(output: str) -> None:
    outcome = run_check("json_schema", PERSON, output)
    assert outcome.status == "failed" and "no valid JSON" in outcome.detail


def test_a_schema_for_text_checks_the_text_itself() -> None:
    schema = {"type": ["string", "null"], "maxLength": 9}
    assert run_check("json_schema", schema, '{"a": 1}').status == "passed"
    assert run_check("json_schema", schema, "much too long").status == "failed"


def test_long_values_are_cut_in_messages() -> None:
    assert len(run_check("json_schema", {"type": "object"}, ["x" * 5000]).detail) < 400


@pytest.mark.parametrize(
    ("arg", "message"),
    [
        ({"type": "objekt"}, "not a valid JSON Schema at type"),
        ({"properties": {"a": {"pattern": "[a"}}}, "not a valid JSON Schema at properties.a.pattern"),
        ("object", "needs a schema"),
        ({"$ref": "https://example.com/x.json"}, "cannot find `https://example.com/x.json`"),
        ({"items": [{"$ref": "#/$defs/nope"}], "$schema": "http://json-schema.org/draft-07/schema#"}, "nope"),
    ],
)
def test_rejects_bad_schemas_when_loaded(arg: Any, message: str) -> None:
    assert message in load_error("json_schema", arg)


def test_local_references_work_and_ref_can_be_plain_data() -> None:
    schema = {
        "$defs": {"id": {"type": "integer"}},
        "properties": {"a": {"$ref": "#/$defs/id"}, "$ref": {"const": {"$ref": "gone"}}},
    }
    assert run_check("json_schema", schema, {"a": 1, "$ref": {"$ref": "gone"}}).status == "passed"
    assert run_check("json_schema", schema, {"a": "1"}).status == "failed"


def test_references_through_ids_work() -> None:
    schema = {
        "$id": "https://example.com/root",
        "$defs": {"id": {"$id": "https://example.com/id", "type": "integer"}},
        "properties": {"a": {"$ref": "id"}},
    }
    assert run_check("json_schema", schema, {"a": 1}).status == "passed"


def test_a_missing_reference_found_late_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(schema_module, "_references", lambda schema: iter(()))
    outcome = run_check("json_schema", {"$ref": "https://example.com/x.json"}, {})
    assert outcome.status == "errored" and "not downloaded" in outcome.detail


@pytest.mark.parametrize(
    ("text", "values"),
    [
        (" 42 ", [42]),
        ('a {"b": [1]} c [2]', [{"b": [1]}, [2]]),
        ('{"cut": [1, 2, "x', []),
        ("{curly} [see] {}", [{}]),
        ("[" * 20_000, []),
        ("nothing", []),
    ],
)
def test_finds_json_in_text(text: str, values: list[Any]) -> None:
    assert json_values(text) == values
