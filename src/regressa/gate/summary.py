"""The result in words, for a terminal and for a pull request comment.

Both say the same things in the same order. Step names, labels and check
details come from users and models, so the terminal version strips control and
non-ASCII characters (old Windows consoles cannot print them) and the Markdown
version puts them in code spans, where GitHub renders no HTML, link or mention.
"""

from __future__ import annotations

import math
import re
import textwrap
from collections.abc import Callable, Sequence

from regressa.analysis import NEVER
from regressa.analysis.models import Analysis, CaseOutcome, Change, Interval
from regressa.gate.decision import SCORE_LABELS, describe, fell_too_far, points
from regressa.records import Run, VersionInfo

WIDTH = 79
MAX_NAMES = 10
MAX_DETAIL = 200
_LABEL_WIDTH = 11

Quote = Callable[[str], str]
"""Makes text from a user or a model safe for the place it is shown."""


def terminal(analysis: Analysis, run: Run) -> str:
    """Plain ASCII, at most 79 columns wide."""
    lines = [f"{analysis.verdict.result}: {_headline(analysis, run)}", ""]
    for label, text in _facts(analysis, run, _ascii):
        lines += textwrap.wrap(
            _ascii(text),
            WIDTH,
            initial_indent=label.ljust(_LABEL_WIDTH),
            subsequent_indent=" " * _LABEL_WIDTH,
        )
    return "\n".join(lines) + "\n"


def markdown(analysis: Analysis, run: Run) -> str:
    """GitHub-flavoured Markdown for a pull request comment or job summary."""
    parts = [f"### Regressa: {analysis.verdict.result}. {_headline(analysis, run)}"]
    parts += [f"**{label}:** {text}" for label, text in _facts(analysis, run, _code, _sentence)]
    if len(analysis.steps) > 1:
        parts.append(_step_table(analysis))
    return "\n\n".join(parts) + "\n"


def _headline(analysis: Analysis, run: Run) -> str:
    result = analysis.verdict.result
    if result == "INVALID":
        return "Too little of the run is usable to judge."
    if result == "WARN":
        return "The score fell, but it could be chance."
    if result == "PASS":
        return "No clear drop found." if run.compares else "One version was scored."
    if fell_too_far(analysis.score, run.config.allowed_drop / 100):
        return "The new version is worse."
    return "A must-pass case broke." if run.compares else "A must-pass case does not pass."


def _facts(
    analysis: Analysis, run: Run, quote: Quote, sentence: Quote = lambda text: text
) -> list[tuple[str, str]]:
    """Labelled facts, most important first. `sentence` handles text that already has quoted names."""
    label = SCORE_LABELS[analysis.score_name]
    allowed = run.config.allowed_drop / 100
    said = describe(analysis.score, allowed, label)
    reasons = " ".join(sentence(reason) for reason in analysis.verdict.reasons if reason != said)
    where = [
        ("Where", sentence(analysis.blame.reason) if analysis.blame else ""),
        ("Example", _example(analysis, quote)),
    ]
    why = [("Why", reasons)]
    facts = [
        *(where + why if analysis.blame and analysis.blame.step else why + where),
        ("Score", _score(analysis.score, label, allowed)),
        ("Lost", _names(analysis, "lost", quote)),
        ("Gained", _names(analysis, "gained", quote)),
        ("Cost", _cost(analysis.metrics.get("usd"), "$", "", 2)),
        ("Time", _cost(analysis.metrics.get("seconds"), "", " s", 1)),
        ("Left out", _left_out(run)),
        ("Limits", _detectable(analysis, run)),
        ("Compared" if run.compares else "Tested", _versions(run, quote)),
    ]
    return [(name, text) for name, text in facts if text]


def _left_out(run: Run) -> str:
    """Said even when it is little enough for a verdict, so that a PASS never hides it."""
    planned = len(run.versions) * len(run.cases) * run.config.trials
    unusable = planned - sum(trial.usable for trial in run.trials)
    if unusable <= 0:
        return ""
    why = next((trial.error for trial in run.trials if not trial.usable and trial.error), None)
    example = f", such as: {_cut(why)}" if why else ""
    return f"{unusable} of {planned} runs could not be used{example}"


def _example(analysis: Analysis, quote: Quote) -> str:
    example = analysis.blame.example if analysis.blame else None
    if example is None:
        return ""
    detail = f": {quote(_cut(example.check.detail))}" if example.check.detail.strip() else ""
    return f"case {quote(example.case_id)} now fails {quote(_cut(example.check.name))}{detail}"


def _score(score: Change, label: str, allowed: float) -> str:
    if score.candidate is None:
        return ""
    now = points(score.candidate)
    if score.base is None:
        return f"{label} {now}{_spread(score.interval, signed=False)}"
    if score.difference is None:
        return ""
    limit = f"; {points(allowed)} allowed" if allowed else ""
    change = f"{points(score.difference, signed=True)} points{_spread(score.interval, signed=True)}{limit}"
    return f"{label} {points(score.base)} -> {now}, {change}"


def _spread(interval: Interval | None, *, signed: bool) -> str:
    if interval is None:
        return ""
    low, high = (points(end, signed=signed) for end in (interval.low, interval.high))
    return f" (95% interval {low} to {high})"


def _names(analysis: Analysis, outcome: CaseOutcome, quote: Quote) -> str:
    names = [case.case_id for case in analysis.cases if case.outcome == outcome]
    if not names:
        return ""
    listed = ", ".join(quote(name) for name in names[:MAX_NAMES])
    rest = f" and {len(names) - MAX_NAMES} more" if len(names) > MAX_NAMES else ""
    return f"{len(names)} of {_count(len(analysis.cases), 'case')}: {listed}{rest}"


def _cost(change: Change | None, before: str, after: str, decimals: int) -> str:
    if change is None:
        return ""
    values = [value for value in (change.base, change.candidate) if value is not None]
    return f"{' -> '.join(f'{before}{_number(value, decimals)}{after}' for value in values)} per run"


def _number(value: float, decimals: int) -> str:
    """Two significant digits for small values, so $0.0012 does not read as $0.00."""
    if 0 < value < 1:
        decimals = max(decimals, 1 - math.floor(math.log10(value)))
    return f"{value:.{decimals}f}"


def _detectable(analysis: Analysis, run: Run) -> str:
    """What a PASS or WARN does not rule out."""
    drop = analysis.smallest_detectable_drop
    if drop is None or analysis.verdict.result not in ("PASS", "WARN"):
        return ""
    size = f"With {_count(len(run.cases), 'case')} and {_count(run.config.trials, 'run')} each"
    if drop >= NEVER:
        return f"{size}, even a total collapse could go unnoticed. Add cases or trials."
    return f"{size}, a drop smaller than about {100 * drop:.0f} points could go unnoticed."


def _versions(run: Run, quote: Quote) -> str:
    size = f"{_count(len(run.cases), 'case')}, {_count(run.config.trials, 'run')} each"
    return f"{' -> '.join(_version(version, quote) for version in run.versions)}; {size}"


def _version(version: VersionInfo, quote: Quote) -> str:
    notes = [
        *([version.commit[:7]] if version.commit else []),
        *(["uncommitted changes"] if version.dirty else []),
        *(quote(_cut(f"{name}={value}")) for name, value in version.env.items()),
    ]
    return quote(_cut(version.label)) + (f" ({', '.join(notes)})" if notes else "")


def _step_table(analysis: Analysis) -> str:
    rows = ["| Step | Old | New | Change |", "|---|---|---|---|"]
    for step in analysis.steps:
        change = step.change
        old = _step_rate(change.base, step.base_runs)
        new = _step_rate(change.candidate, step.candidate_runs)
        moved = "-" if change.difference is None else points(change.difference, signed=True)
        spread = _spread(change.interval, signed=change.base is not None) if change.interval else ""
        name = _code(_cut(step.step)).replace("|", "\\|")
        rows.append(f"| {name} | {old} | {new} | {moved}{spread}{' **broke**' if step.broke else ''} |")
    return "\n".join(rows)


def _step_rate(rate: float | None, runs: int) -> str:
    return "-" if rate is None else f"{points(rate)} ({_count(runs, 'run')})"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _cut(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_DETAIL else f"{text[: MAX_DETAIL - 3]}..."


def _ascii(text: str) -> str:
    escaped = " ".join(text.split()).encode("ascii", "backslashreplace").decode("ascii")
    return "".join(char if char.isprintable() else "?" for char in escaped)


def _code(text: str) -> str:
    """A code span that the text cannot end, because its fence is longer than any run of backticks inside."""
    text = "".join(char if char.isprintable() else " " for char in text)
    text = " ".join(text.split()) or "(empty)"
    fence = "`" * (max((len(run) for run in re.findall("`+", text)), default=0) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _sentence(text: str) -> str:
    """A sentence from the analysis, whose names are already between backticks."""
    parts: Sequence[str] = text.split("`")
    if len(parts) % 2 == 0:
        return _code(text)
    return "".join(_code(part) if place % 2 else _plain(part) for place, part in enumerate(parts))


def _plain(text: str) -> str:
    """Escapes Markdown and HTML. The invisible character stops @name from notifying anyone."""
    escaped = re.sub(r"([\\*_\[\]|<>&#])", r"\\\1", re.sub(r"\s+", " ", text))
    return escaped.replace("@", "@&#8203;")
