"""What people read: short, in the right order, and safe to paste into a pull request."""

import re
import subprocess
import sys
from typing import Any

import pytest
from analysis_builders import Words, make_run, same

from regressa.analysis import analyse
from regressa.analysis.models import Analysis
from regressa.gate.summary import markdown, terminal
from regressa.records import Run

RAG = ("retrieve", "rerank", "answer")
ATTACKS = ("<img src=x onerror=alert(1)>", "@octocat", "a|b", "``x``", "`", "**b**\n# title", "[x](http://y)")


def both(run: Run) -> tuple[str, str]:
    analysis = analyse(run)
    return terminal(analysis, run), markdown(analysis, run)


def flat(text: str) -> str:
    return " ".join(text.split())


def in_order(text: str, *parts: str) -> bool:
    places = [text.index(part) for part in parts]
    return places == sorted(places)


def outside_code(text: str) -> str:
    """What GitHub would render as Markdown: everything but code spans, matched as CommonMark does."""
    return re.sub(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", "", text)


def broken_rerank(**config: Any) -> Run:
    now: Words = {**same(12, ["fail:rerank"] * 3), "good": ["ok"] * 3}
    before: Words = {**same(12, ["ok"] * 3), "good": ["fail:answer"] * 3}
    return make_run(before, now, steps=RAG, **config)


def test_a_failure_leads_with_the_verdict_then_the_step() -> None:
    for text in map(flat, both(broken_rerank())):
        assert in_order(
            text,
            "FAIL",
            "The new version is worse",
            "`rerank` passed 39 of 39 runs before and 3 of 39 now",
            "contains rerank",
            "92.3 -> 7.7",
            "12 of 13 cases",
            "and 2 more",
            "$0.01",
            "1.0 s",
            "main",
        )
        assert "main -> working copy" in text.replace("`", "")
        assert "95% interval" in text and "unnoticed" not in text


def test_a_pass_says_what_could_have_been_missed() -> None:
    for text in both(make_run(same(30, ["ok"] * 3), same(30, ["ok"] * 3))):
        assert "PASS" in text and "No clear drop" in text
        assert re.search(
            r"With 30 cases and 3 runs each, a drop smaller than about \d+ points could go unnoticed",
            flat(text),
        )
        assert "Lost" not in text and "Gained" not in text


def test_a_warning_says_it_could_be_chance() -> None:
    for text in both(make_run({"a": ["ok"]}, {"a": ["fail:answer"]}, trials=1)):
        assert "WARN" in text and "could be chance" in text
        assert "With 1 case and 1 run each, even a total collapse could go unnoticed" in flat(text)


def test_an_invalid_run_says_why() -> None:
    for text in both(make_run(same(4, ["ok"]), same(4, ["outage"]))):
        assert in_order(flat(text), "INVALID", "nothing to compare", "No step has usable runs of both")


def test_a_must_pass_case_is_named() -> None:
    run = make_run(
        same(30, ["ok"] * 3), {**same(30, ["ok"] * 3), "c4": ["fail:answer"] * 3}, must_pass=["c4"]
    )
    for text in map(flat, both(run)):
        assert in_order(
            text, "FAIL", "A must-pass case broke", "`c4` passed 3 of 3 runs before and 0 of 3 now"
        )


def test_the_allowed_drop_is_shown() -> None:
    for text in map(flat, both(broken_rerank(allowed_drop=5))):
        assert "5 allowed" in text


def test_a_single_version() -> None:
    for text in map(flat, both(make_run(None, same(4, ["ok", "fail:answer"])))):
        assert "PASS" in text and "50 (95% interval" in text and "->" not in text and "unnoticed" not in text
    for text in both(make_run(None, {"a": ["fail:answer"]}, must_pass=["a"])):
        assert "FAIL" in text and "A must-pass case does not pass" in text


def test_versions_show_their_commit_and_settings() -> None:
    run = broken_rerank()
    old = run.versions[0].model_copy(update={"commit": "0123456789abcdef"})
    new = run.versions[1].model_copy(update={"dirty": True, "env": {"MODEL": "small"}})
    for text in map(flat, both(run.model_copy(update={"versions": (old, new)}))):
        assert "main (0123456)" in text.replace("`", "")
        assert "working copy (uncommitted changes, MODEL=small)" in text.replace("`", "")


def hostile(text: str) -> tuple[Analysis, Run]:
    run = make_run(same(8, ["ok"] * 3), same(8, [f"fail:{text}"] * 3), steps=(text, "answer"))
    trials = tuple(
        trial.model_copy(
            update={
                "checks": tuple(c.model_copy(update={"detail": text, "name": text}) for c in trial.checks)
            }
        )
        for trial in run.trials
    )
    versions = tuple(version.model_copy(update={"label": text}) for version in run.versions)
    run = run.model_copy(update={"trials": trials, "versions": versions})
    return analyse(run), run


@pytest.mark.parametrize("text", ATTACKS)
def test_markdown_shows_untrusted_text_as_text(text: str) -> None:
    analysis, run = hostile(text)
    rendered = markdown(analysis, run)
    plain = outside_code(rendered)
    assert "<" not in plain and "@" not in plain and "**b**" not in plain and "](" not in plain
    assert "`" not in plain and "\n# title" not in rendered
    table = [line for line in rendered.splitlines() if line.startswith("|")]
    assert table and all(len(re.findall(r"(?<!\\)\|", line)) == 5 for line in table)


@pytest.mark.parametrize("text", [*ATTACKS, "caf\u00e9 \u2192 \x1b[31mred\x07", "x" * 300])
def test_terminal_is_plain_ascii_at_80_columns(text: str) -> None:
    rendered = terminal(*hostile(text))
    assert rendered.isascii()
    assert all(line.isprintable() and len(line) <= 80 for line in rendered.splitlines())


def test_a_stray_backtick_in_a_sentence_cannot_open_code() -> None:
    analysis, run = hostile("fine")
    assert analysis.blame is not None
    blame = analysis.blame.model_copy(update={"reason": "odd ` @me <b> *x*"})
    plain = outside_code(markdown(analysis.model_copy(update={"blame": blame}), run))
    assert "@me" not in plain and "<b>" not in plain


def test_long_details_are_cut() -> None:
    _, run = hostile("find")
    check = run.trials[24].checks[0].model_copy(update={"detail": "y" * 5000})
    trial = run.trials[24].model_copy(update={"checks": (check, *run.trials[24].checks[1:])})
    run = run.model_copy(update={"trials": (*run.trials[:24], trial, *run.trials[25:])})
    assert "y" * 197 + "..." in markdown(analyse(run), run)
    assert "y" * 198 not in markdown(analyse(run), run)


def test_a_check_without_a_detail_and_a_score_that_is_missing() -> None:
    analysis, run = hostile("find")
    check = run.trials[24].checks[0].model_copy(update={"detail": ""})
    trial = run.trials[24].model_copy(update={"checks": (check, *run.trials[24].checks[1:])})
    run = run.model_copy(update={"trials": (*run.trials[:24], trial, *run.trials[25:])})
    assert "now fails `find`\n" in markdown(analyse(run), run)
    empty = run.model_copy(update={"trials": ()})
    assert "Score" not in terminal(analyse(empty), empty)
    assert terminal(analysis, run).startswith("FAIL")


def test_the_gate_loads_without_numpy() -> None:
    """The command line imports it on every start."""
    code = "import sys, regressa.gate.summary; sys.exit('numpy' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0
