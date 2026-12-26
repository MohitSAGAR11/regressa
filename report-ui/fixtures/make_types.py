"""Writes src/types.ts from the pydantic models, so the two cannot disagree.

    uv run --no-sync python report-ui/fixtures/make_types.py

tests/unit/test_report.py fails when the file on disk is out of date.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from regressa.analysis.models import ReportData

TARGET = Path(__file__).parent.parent / "src" / "types.ts"
HEADER = """\
// Written by fixtures/make_types.py from the pydantic models. Do not edit.

export type Json = string | number | boolean | null | readonly Json[] | { readonly [key: string]: Json };
"""
SCALARS = {"string": "string", "integer": "number", "number": "number", "boolean": "boolean", "null": "null"}


def ts_type(schema: dict[str, Any]) -> str:
    if "$ref" in schema:
        name: str = schema["$ref"].rsplit("/", 1)[-1]
        return "Json" if name == "JsonValue" else name
    literals = [schema["const"]] if "const" in schema else schema.get("enum", [])
    if options := [*map(json.dumps, literals), *map(ts_type, schema.get("anyOf", []))]:
        return " | ".join(options)
    kind = schema.get("type")
    if kind == "array":
        item = ts_type(schema["items"])
        return f"readonly ({item})[]" if "|" in item else f"readonly {item}[]"
    if kind == "object" and "additionalProperties" in schema:
        return f"Readonly<Record<string, {ts_type(schema['additionalProperties'])}>>"
    if kind in SCALARS:
        return SCALARS[kind]
    raise ValueError(f"no TypeScript type for {schema}")


def ts_interface(name: str, schema: dict[str, Any]) -> str:
    fields = "".join(
        f"  readonly {field}: {ts_type(field_schema)};\n"
        for field, field_schema in schema["properties"].items()
    )
    return f"export interface {name} {{\n{fields}}}\n"


def render_types() -> str:
    schema = ReportData.model_json_schema(mode="serialization")
    models = {**schema.pop("$defs"), "ReportData": schema}
    interfaces = [ts_interface(name, body) for name, body in models.items() if name != "JsonValue"]
    return "\n".join([HEADER, *interfaces])


if __name__ == "__main__":
    TARGET.write_text(render_types(), encoding="utf-8", newline="\n")
