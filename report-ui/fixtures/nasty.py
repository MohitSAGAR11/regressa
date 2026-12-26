"""A run whose texts try to break the page: markup, huge strings, odd Unicode, crashes, repeated steps."""

from __future__ import annotations

from build import contains, finished, make_run, spec, step
from pydantic import JsonValue

from regressa.config.models import Case
from regressa.records import Run, Side, Trial, TrialKey
from regressa.trace.events import ErrorEvent, Event, ModelCallEvent, ToolEvent

ATTACK = (
    "</script><img src=x onerror=\"document.title='broken'\"><!--<script>document.title='broken'</script>"
)
LONG_NAME = "a-step-with-a-very-long-name-that-has-no-spaces-in-it-at-all"
STEPS = ("read <input>", "रिट्रीव", "انتخاب", LONG_NAME, "route", "draft", "answer")
"""Enough of them that the band runs down the page even on a wide screen."""
MIXED = (
    "日本語のテスト。返品は30日以内です。\nהחזרה תוך 30 יום\nوصول الطلب خلال ٣٠ يومًا\n"
    "वापसी 30 दिनों में 👩‍👩‍👧‍👦 e\u0301 vs é"
)
HIDDEN = "user\u202egnp.exe\u202c and zero\u200bwidth and a bell \u0007 and \u2028 and \x85"
LONG_WORD = "x" * 6000
HUGE = "\n".join(f"line {n}: the parcel is still in transit" for n in range(1, 700))


def _outputs(side: Side, trial: int) -> dict[str, JsonValue]:
    changed = "seven days" if side == "candidate" else "30 days"
    return {
        STEPS[0]: ATTACK,
        STEPS[1]: {"text": MIXED, ATTACK: ATTACK, "big": 12345678901234567890, "nested": [[[["deep"]]]]},
        STEPS[2]: MIXED if side == "base" else MIXED.replace("30", "7"),
        STEPS[3]: f"{HUGE}\n{changed} {trial}",
        STEPS[4]: None,
        STEPS[5]: "",
        STEPS[6]: f"{HIDDEN}\n{LONG_WORD}\n{ATTACK}\n{changed}",
    }


def _trial(side: Side, case_id: str, number: int) -> Trial:
    outputs = _outputs(side, number)
    events: tuple[Event, ...] = (
        step(STEPS[0], "first attempt, replaced by the next"),
        *(step(name, value) for name, value in outputs.items()),
        ToolEvent(tool=ATTACK, args={"path": "C:\\temp\\\u202etxt.exe"}, result=ATTACK),
        ToolEvent(tool="nothing"),
        ErrorEvent(error=f"warning: {ATTACK}"),
        ModelCallEvent(model="модель/テスト", status=500, request=ATTACK, response=None),
    )
    wanted = {2: "3", 3: "30 days", 6: "30 days"}
    checks = [contains(i, STEPS[i], words, outputs[STEPS[i]]) for i, words in wanted.items()]
    return finished(
        TrialKey(side=side, case_id=case_id, trial=number), outputs[STEPS[-1]], events, checks, 84_000
    )


def _crashed(side: Side, case_id: str, number: int) -> Trial:
    trace = "\n".join(f'  File "/srv/app/{n}.py", line {n}, in call_{n}' for n in range(60))
    return Trial(
        key=TrialKey(side=side, case_id=case_id, trial=number),
        status="failed",
        events=(step(STEPS[0], None),),
        error=f"exit code 1\nTraceback (most recent call last):\n{trace}\nValueError: {ATTACK}",
        duration_ms=120_000,
    )


def nasty() -> Run:
    checks = tuple(spec("contains", "30 days", name) for name in STEPS)
    cases = [
        Case(id="markup", input=ATTACK, checks=checks, must_pass=True, tags=(ATTACK, "日本"), source=ATTACK),
        Case(id="C" * 100, input={"q": MIXED, "n": None}, checks=checks, tags=("a-tag-" * 12,)),
        Case(id="crash", input=None, checks=checks),
        Case(id="never-ran", input=[1, 2.5, True], checks=checks),
    ]
    trials = [
        _trial(side, case.id, n) for side in ("base", "candidate") for case in cases[:2] for n in range(3)
    ]
    crashes = [
        _trial("base", "crash", 0),
        _crashed("candidate", "crash", 0),
        _crashed("candidate", "crash", 1),
    ]
    return make_run("nasty", cases, [*trials, *crashes], steps=STEPS, command=f"echo '{ATTACK}'")
