"""`regressa label` and `regressa calibrate`: is the judge worth trusting?"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from regressa.checks.calibration import Agreement, Sample, agreement, pick
from regressa.config.models import Project
from regressa.errors import RegressaError
from regressa.session import open_store

ENOUGH = 60
"""With fewer labels the interval is too wide to say much."""

ANSWERS = {"y": True, "yes": True, "n": False, "no": False}
RULE = "-" * 72

Say = Callable[[str], Any]
Prompt = Callable[[str], str]


def ask_labels(project: Project, run_id: str | None, count: int, *, prompt: Prompt, say: Say) -> int:
    """Asks for up to `count` labels and returns how many were given. Each is saved at once."""
    with open_store(project) as store:
        run = store.load_run(run_id or store.latest_run_id())
        samples = pick([run], store.labels([run.id]), count)
        if not samples:
            raise RegressaError(f"{run.id} has no judge answers left to label")
        say(f"{len(samples)} answers. The judge's verdict stays hidden. y = yes, n = no, s = skip, q = stop.")
        given = 0
        for number, sample in enumerate(samples, 1):
            say(_shown(sample, f"{number} of {len(samples)}"))
            answer = _answer(prompt, say)
            if answer == "q":
                break
            if answer in ANSWERS:
                store.save_label(run.id, sample.label(passed=ANSWERS[answer]))
                given += 1
    say(f"saved {given} labels; see `regressa calibrate`")
    return given


def _answer(prompt: Prompt, say: Say) -> str:
    while True:
        answer = prompt("y/n/s/q").strip().lower()
        if answer in ANSWERS or answer in ("s", "q"):
            return answer
        say("Please type y, n, s or q.")


def _shown(sample: Sample, position: str) -> str:
    context = f"\nInput: {sample.context}\n" if sample.context else ""
    text = f"\n{RULE}\n{position}{context}\n{sample.output}\n\nQuestion: {sample.question}"
    # Control characters from a model could rewrite the screen or fill the clipboard.
    return "".join(
        char if char.isprintable() or char in "\n\t" else "\N{REPLACEMENT CHARACTER}" for char in text
    )


def calibration_text(project: Project) -> str:
    with open_store(project) as store:
        labels = {run_id: given for run_id, given in store.labels(store.run_ids()).items() if given}
        result = agreement([store.load_run(run_id) for run_id in labels], labels)
    if result.rate is None or result.interval is None:
        raise RegressaError("no labels yet; start with `regressa label`")
    return "\n".join(_lines(result, result.rate, (result.interval.low, result.interval.high)))


def _lines(result: Agreement, rate: float, interval: tuple[float, float]) -> list[str]:
    low, high = interval
    lines = [
        f"The judge agrees with you on {result.agreed} of {result.labelled} answers ({rate:.0%}).",
        f"With this many labels, the true figure is likely between {low:.0%} and {high:.0%}.",
        f"Judge said no, you said yes: {result.too_strict}. "
        f"Judge said yes, you said no: {result.too_lenient}.",
        "The answers shown to you were balanced between yes and no verdicts, not a typical mix.",
    ]
    if result.kappa is not None:
        lines.append(f"Cohen's kappa: {result.kappa:.2f} (0 is no better than chance, 1 is full agreement).")
    if result.without_verdict:
        lines.append(f"{result.without_verdict} labels were left out: their check has no verdict now.")
    if result.labelled < ENOUGH:
        lines.append(f"Label at least {ENOUGH} before quoting this number.")
    return lines
