"""`regressa init`: a config and first cases that work after small edits."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import typer

from regressa.config.loader import CONFIG_NAME
from regressa.errors import RegressaError
from regressa.model import Frozen

Kind = Literal["run", "url", "function"]

QUESTIONS: dict[Kind, str] = {
    "run": "Command that reads one case as JSON on stdin and prints the answer",
    "url": "Address that takes one case as JSON by POST, with {port} for the port",
    "function": "Function to call with one case, as package.module:name",
}

CONFIG = """\
# How to run your app once. The case input arrives as JSON{how}.
app:
  {app}
  # setup: npm ci                  # run once in each version that is checked out
  # env: [OPENROUTER_API_KEY]      # variables your app needs; their values are never stored

# The steps your app goes through, in order. Optional, but this is what lets
# Regressa say which one broke. Your app reports a step by appending a line of
# JSON to the file named in $REGRESSA_TRACE:
#   {{"step": "retrieve", "output": ["first passage", "second passage"]}}
# steps: [retrieve, answer]

cases: cases/*.yaml
trials: 3                          # model answers vary, so each case runs several times
"""

CASES = """\
# Replace these with real questions and what a right answer must contain.
- id: greeting
  input: { question: "Hello, who are you?" }
  checks:
    - not_contains: "error"

- id: known-fact
  input: { question: "How many days do I have to return shoes?" }
  must_pass: true
  checks:
    - contains: "30 days"

- id: number
  input: { question: "What is 12 times 12?" }
  checks:
    - number: { value: 144 }
"""


class Choice(Frozen):
    kind: Kind
    value: str
    start: str | None = None


def choose(
    *, run: str | None, url: str | None, function: str | None, start: str | None = None, ask: bool
) -> Choice:
    options: dict[Kind, str | None] = {"run": run, "url": url, "function": function}
    given = [Choice(kind=kind, value=value, start=start) for kind, value in options.items() if value]
    if len(given) > 1:
        raise RegressaError("give only one of --run, --url and --function")
    if start and not url:
        raise RegressaError("--start is the command that starts the server at --url")
    if url and "{port}" in url and not start:
        raise RegressaError("a --url with {port} needs --start, the command that starts the server")
    if given:
        return given[0]
    if not ask:
        raise RegressaError("say how to run your app with --run, --url or --function")
    return _ask()


def _ask() -> Choice:
    typer.echo("How does Regressa reach your app?")
    typer.echo("  1  a command\n  2  a web address\n  3  a Python function")
    kinds = dict(zip("123", QUESTIONS, strict=True))
    while (number := typer.prompt("Choose 1, 2 or 3", default="1").strip()) not in kinds:
        pass
    kind = kinds[number]
    value = typer.prompt(QUESTIONS[kind]).strip()
    if kind != "url" or "{port}" not in value:
        return Choice(kind=kind, value=value)
    return Choice(kind=kind, value=value, start=typer.prompt("Command that starts it, with {port}").strip())


def write(folder: Path, choice: Choice) -> tuple[Path, ...]:
    config, cases = folder / CONFIG_NAME, folder / "cases" / "first.yaml"
    for path in (config, cases):
        if path.exists():
            raise RegressaError(f"{path} already exists; nothing was changed")
    cases.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(config_text(choice), encoding="utf-8", newline="\n")
    cases.write_text(CASES, encoding="utf-8", newline="\n")
    return config, cases


def config_text(choice: Choice) -> str:
    # JSON strings are valid YAML, and safe whatever the command contains.
    lines = [f"{choice.kind}: {json.dumps(choice.value, ensure_ascii=False)}"]
    if choice.start:
        lines.insert(0, f"start: {json.dumps(choice.start, ensure_ascii=False)}")
    how = {"run": " on stdin", "url": " in the request body", "function": "-like data, as its argument"}
    return CONFIG.format(app="\n  ".join(lines), how=how[choice.kind])
