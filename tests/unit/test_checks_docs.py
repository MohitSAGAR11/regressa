"""The examples in each check's docstring are what users copy, so they must load."""

import re
from importlib import import_module

import pytest
import yaml

from regressa.checks import KINDS, parse_arg
from regressa.config.models import CheckSpec

MODULES = ("text", "schema", "items", "tools", "command", "python", "judge")


def examples(module: str) -> list[CheckSpec]:
    doc = import_module(f"regressa.checks.{module}").__doc__ or ""
    first_line = re.compile(rf"- ({'|'.join(KINDS)}):")
    blocks = [block for block in doc.split("\n\n") if first_line.match(block)]
    return [CheckSpec.model_validate(check) for block in blocks for check in yaml.safe_load(block)]


@pytest.mark.parametrize("module", MODULES)
def test_examples_load(module: str) -> None:
    found = examples(module)
    assert found
    for spec in found:
        parse_arg(spec)


def test_every_kind_has_an_example() -> None:
    assert {spec.kind for module in MODULES for spec in examples(module)} == set(KINDS)
