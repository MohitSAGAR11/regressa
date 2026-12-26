"""json_schema: the output must fit a JSON Schema, written inline.

- json_schema:
    type: object
    required: [name, total]
    properties: { total: { type: number } }

When the output is text, the JSON inside it is checked, unless the schema asks for
a string. Schemas are never downloaded, so `$ref` only works within the schema.
`format` is not enforced, which is JSON Schema's default.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated, Any

from jsonschema import ValidationError
from jsonschema.exceptions import SchemaError
from jsonschema.protocols import Validator
from jsonschema.validators import Draft202012Validator, validator_for
from pydantic import AfterValidator, BeforeValidator, JsonValue
from referencing import Registry
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012

from regressa.checks.base import CheckContext, Outcome, errored, failed, passed, register
from regressa.checks.values import bad_argument, json_values, largest, shorten

PROBLEMS_SHOWN = 3
MESSAGE_CHARS = 120
_PLAIN_DATA = frozenset({"const", "enum", "default", "examples"})
"""Keywords whose content only looks like a schema."""

Schema = dict[str, Any]


def _is_object(value: object) -> object:
    if not isinstance(value, dict):
        raise bad_argument("needs a schema, such as {type: object}")
    return value


def _valid(schema: Schema) -> Schema:
    try:
        validator_for(schema, default=Draft202012Validator).check_schema(schema)
    except SchemaError as err:
        where = f" at {_path(err)}" if err.absolute_path else ""
        raise bad_argument(f"not a valid JSON Schema{where}: {_message(err)}") from err
    missing = next((ref for ref in _references(schema) if not _resolves(schema, ref)), None)
    if missing is not None:
        raise bad_argument(f"cannot find `{missing}`; put it under `$defs`, as schemas are not downloaded")
    return schema


def _references(schema: Any) -> Iterator[str]:
    if isinstance(schema, dict):
        for key, value in schema.items():
            if key == "$ref" and isinstance(value, str):
                yield value
            elif key not in _PLAIN_DATA:
                yield from _references(value)
    elif isinstance(schema, list):
        for item in schema:
            yield from _references(item)


def _resolves(schema: Schema, ref: str) -> bool:
    if "$id" in schema:
        return True  # `$id` changes what references mean; a missing one is found when used.
    resource = DRAFT202012.create_resource(schema)
    try:
        Registry().with_resource("", resource).resolver().lookup(ref)
    except Unresolvable:
        return False
    return True


def _json_schema(schema: Schema, ctx: CheckContext) -> Outcome:
    output = ctx.output
    if isinstance(output, str) and not _wants_text(schema):
        values = json_values(output)
        if not values:
            return failed(f"no valid JSON in the output: {shorten(output)}")
        output = largest(values)
    validator = validator_for(schema, default=Draft202012Validator)(schema, registry=Registry())
    try:
        problems = _problems(validator, output)
    except Unresolvable as err:
        return errored(f"cannot find `{err.ref}`; schemas are not downloaded")
    if not problems:
        return passed()
    more = f"; and {len(problems) - PROBLEMS_SHOWN} more" if len(problems) > PROBLEMS_SHOWN else ""
    return failed("; ".join(problems[:PROBLEMS_SHOWN]) + more)


def _problems(validator: Validator, output: JsonValue) -> list[str]:
    errors = sorted(validator.iter_errors(output), key=lambda err: [str(p) for p in err.absolute_path])
    return [f"{_path(err) or 'top level'}: {_message(err)}" for err in errors]


def _wants_text(schema: Schema) -> bool:
    wanted = schema.get("type")
    return wanted == "string" or (isinstance(wanted, list) and "string" in wanted)


def _path(err: ValidationError | SchemaError) -> str:
    return ".".join(str(part) for part in err.absolute_path)


def _message(err: ValidationError | SchemaError) -> str:
    """Cut in the middle, as messages quote the value first and it can be the entire output."""
    text, half = err.message, MESSAGE_CHARS // 2
    return text if len(text) <= MESSAGE_CHARS else f"{text[:half]}...{text[-half:]}"


register("json_schema", Annotated[Schema, BeforeValidator(_is_object), AfterValidator(_valid)], _json_schema)
