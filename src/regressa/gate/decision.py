"""Turns the numbers into one word and an exit code.

Checked in this order: FAIL, INVALID, WARN, PASS.

FAIL comes before INVALID because outages can hide a drop but not create one.
A trial is unusable when a service was down, not when an answer was wrong, and
the comparison only uses cases both versions could be scored on. What remains
is less evidence, which makes the interval wider; if it still shows a drop, the
drop is real and says so. INVALID comes before WARN and PASS because "nothing
found" means little when much of the run is missing. The same goes for a version
that crashed every time: two broken setups score the same, and that is no PASS.

Only one score decides. Testing every metric would raise the number of false
failures with each metric added.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from regressa.analysis.models import CaseChange, Change, Verdict, VerdictName
from regressa.config.models import Config, ScoreName
from regressa.records import Side

MAX_UNUSABLE = 0.1
MAX_LISTED = 5
MAX_ERROR = 300
_TOLERANCE = 1e-9
_EXIT_CODES: Mapping[VerdictName, int] = {"PASS": 0, "WARN": 0, "FAIL": 1, "INVALID": 2}

SCORE_LABELS: Mapping[ScoreName, str] = {
    "pass_rate": "pass rate",
    "f1": "F1 score",
    "precision": "precision",
    "recall": "recall",
}
SIDE_LABELS: Mapping[str, str] = {"base": "old version", "candidate": "new version"}


def decide(
    *,
    score: Change,
    cases: Sequence[CaseChange],
    errored: Mapping[str, float],
    silent: Mapping[Side, str],
    config: Config,
    compares: bool,
) -> Verdict:
    """`errored` is the share of unusable trials per side, `silent` the sides that never gave an
    answer, with an example of why. `compares` is False for a single version."""
    allowed = config.allowed_drop / 100
    fell = fell_too_far(score, allowed)
    broken = _broken_must_pass(cases, config.trials, compares)
    missing = (
        *(f"The {SIDE_LABELS[side]} never gave an answer: {_shorten(why)}" for side, why in silent.items()),
        *_missing(score, cases, errored, config, compares),
    )
    sentence = describe(score, allowed, SCORE_LABELS[config.score])
    if fell or broken:
        return _verdict("FAIL", (*((sentence,) if fell else ()), *broken, *missing))
    if missing:
        return _verdict("INVALID", missing)
    return _verdict("WARN" if _may_have_fallen(score, allowed) else "PASS", (sentence,))


def points(value: float, *, signed: bool = False) -> str:
    """A fraction as points: 0.667 is `66.7`. A small change never reads as zero."""
    scaled = 100 * value
    text = f"{scaled:.1f}".removesuffix(".0")
    if text in ("0", "-0"):
        text = f"{scaled:.1g}" if abs(scaled) > _TOLERANCE else "0"
    return f"+{text}" if signed and scaled > _TOLERANCE else text


def interval_text(change: Change, *, signed: bool) -> str:
    if change.interval is None:
        return "no interval"
    low, high = (points(end, signed=signed) for end in (change.interval.low, change.interval.high))
    return f"95% interval: {low} to {high}"


def _verdict(result: VerdictName, reasons: Sequence[str]) -> Verdict:
    return Verdict(result=result, reasons=tuple(reasons), exit_code=_EXIT_CODES[result])


def fell_too_far(score: Change, allowed: float) -> bool:
    """Every plausible value of the change is a drop bigger than allowed."""
    if score.difference is None or score.interval is None:
        return False
    return score.interval.high < -allowed - _TOLERANCE


def _may_have_fallen(score: Change, allowed: float) -> bool:
    """The score went down, and a drop bigger than allowed cannot be ruled out.

    With `allowed_drop: 5`, a fall of 2 points whose interval ends at -4 is a
    pass: even the worst plausible case is allowed.
    """
    if score.difference is None or score.interval is None:
        return False
    return score.difference < -_TOLERANCE and score.interval.low < -allowed - _TOLERANCE


def _broken_must_pass(cases: Sequence[CaseChange], trials: int, compares: bool) -> tuple[str, ...]:
    """Must-pass cases that worked and now never do.

    The old version has to have passed most of its trials, so a case that was
    already failing does not block. The new one needs two usable trials, unless
    the config asks for one, so that a single unlucky answer does not block.

    This rule is separate from the 2.5% promise of the interval: each flaky
    case marked must-pass adds its own chance of a false alarm (about 6% for
    one that passes half the time, over three trials).
    """
    enough = min(trials, 2)
    if compares:
        broken = [
            f"Must-pass case `{case.case_id}` passed {case.base_passed} of {case.base_total} runs before "
            f"and 0 of {case.candidate_total} now."
            for case in cases
            if case.must_pass
            and 2 * case.base_passed > case.base_total
            and case.candidate_passed == 0
            and case.candidate_total >= enough
        ]
    else:
        broken = [
            f"Must-pass case `{case.case_id}` passed 0 of {case.candidate_total} runs."
            for case in cases
            if case.must_pass and case.candidate_passed == 0 and case.candidate_total > 0
        ]
    rest = len(broken) - MAX_LISTED
    if rest <= 0:
        return tuple(broken)
    return (*broken[:MAX_LISTED], f"{rest} more must-pass {'case' if rest == 1 else 'cases'} broke too.")


def _shorten(why: str) -> str:
    """The last line of a crash says what went wrong."""
    lines = [line.strip() for line in why.splitlines() if line.strip()] or ["it gave no reason"]
    said = lines[0] if len(lines) == 1 else f"{lines[0]} {lines[-1]}"
    return said if len(said) <= MAX_ERROR else f"{said[: MAX_ERROR - 3]}..."


def _missing(
    score: Change, cases: Sequence[CaseChange], errored: Mapping[str, float], config: Config, compares: bool
) -> tuple[str, ...]:
    """Why too little is known to say that nothing got worse."""
    needed = "a usable run of both versions" if compares else "a usable run"
    purpose = "compare" if compares else "score"
    absent = [case for case in cases if not case.candidate_total or (compares and not case.base_total)]
    if len(absent) == len(cases):
        return (f"No case has {needed}, so there is nothing to {purpose}.",)
    if (score.difference if compares else score.candidate) is None:
        label = SCORE_LABELS[config.score]
        return (f"The {label} could not be worked out for any case, so there is nothing to {purpose}.",)
    # A prompt that changed has no recording. Leaving it out would leave out the change itself.
    replays = config.record is not None and config.record.mode == "replay"
    most = 0.0 if replays else MAX_UNUSABLE
    limit = (
        "a replay needs a recording for each, so run live and commit the new ones"
        if replays
        else f"at most {most:.0%} may"
    )
    unusable = tuple(
        f"{share:.0%} of the {SIDE_LABELS[side]}'s runs could not be used (an outage, a check that could "
        f"not run, or an early stop); {limit}."
        for side, share in errored.items()
        if share > most + _TOLERANCE
    )
    if unusable:
        return unusable
    vital = [f"`{case.case_id}`" for case in absent if case.must_pass]
    if vital:
        return (f"Must-pass {', '.join(vital[:MAX_LISTED])} has no {needed.removeprefix('a ')}.",)
    if len(absent) > MAX_UNUSABLE * len(cases):
        needed = needed.removeprefix("a ")
        return (
            f"{len(absent)} of {len(cases)} cases have no {needed}; at most {100 * MAX_UNUSABLE:.0f}% may.",
        )
    return ()


def describe(score: Change, allowed: float, label: str) -> str:
    """The change of the deciding score in one sentence."""
    if score.candidate is None:
        return f"The {label} could not be worked out."
    now = points(score.candidate)
    if score.base is None or score.difference is None:
        return f"The {label} is {now} ({interval_text(score, signed=False)})."
    interval = interval_text(score, signed=True)
    if abs(score.difference) <= _TOLERANCE:
        return f"The {label} stayed at {now} ({interval})."
    size, before = points(abs(score.difference)), points(score.base)
    if score.difference > 0:
        return f"The {label} rose {size} points, from {before} to {now} ({interval})."
    return f"The {label} fell {size} points, from {before} to {now}{_judge_fall(score, allowed, interval)}."


def _judge_fall(score: Change, allowed: float, interval: str) -> str:
    limit = f"{points(allowed)} points"
    if fell_too_far(score, allowed):
        return f" ({interval})" + (f"; {limit} are allowed" if allowed else "")
    if not _may_have_fallen(score, allowed):
        return f", within the {limit} allowed ({interval})"
    if allowed:
        return f", and a fall of more than the {limit} allowed is possible ({interval})"
    return f", but that could be chance ({interval})"
