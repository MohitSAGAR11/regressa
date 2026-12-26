"""The sample runs, one function each."""

from __future__ import annotations

from collections.abc import Callable
from random import Random

from build import NEW, OLD, contains, finished, make_run, model_call, rate_limited, spec, step
from nasty import nasty
from pydantic import JsonValue
from shop import MUST_PASS, PAGES, QUESTIONS, WRONG_ANSWERS, Question

from regressa.config.models import Case
from regressa.records import CheckResult, Counts, Run, Side, Trial, TrialKey, VersionInfo
from regressa.trace.events import ToolEvent

SHOP_STEPS = ("retrieve", "rerank", "answer")
RERANK_LOST = {
    "refund-window": 3, "refund-time": 3, "refund-used": 3, "customs-duty": 3, "two-parcels": 2,
    "stuck-parcel": 3, "change-address": 3, "leather-wash": 2, "split-sole": 3, "express-cutoff": 1,
}  # fmt: skip
"""In how many of 3 runs the new reranker drops the right page."""
SIDES: tuple[Side, ...] = ("base", "candidate")


def _shop_case(q: Question) -> Case:
    return Case(
        id=q.id,
        input={"question": q.ask},
        checks=(
            spec("contains", PAGES[q.page], "retrieve"),
            spec("contains", PAGES[q.page], "rerank"),
            spec("contains", q.fact, "answer"),
        ),
        must_pass=q.id in MUST_PASS,
        tags=(q.tag,),
    )


def _pages(rng: Random, q: Question, found: bool) -> list[str]:
    group = q.page.split("-", 1)[0]
    near = [k for k in PAGES if k.startswith(group) and k != q.page]
    rest = [k for k in PAGES if k not in near and k != q.page]
    others = [*near, *rng.sample(rest, 5)][: 4 if found else 5]
    keys = [*others[:1], q.page, *others[1:]] if found else others
    return [PAGES[k] for k in keys]


def _shop_trial(rng: Random, side: Side, q: Question, trial: int, *, keep: bool, fact: bool = True) -> Trial:
    found = rng.random() > 0.02
    pages = _pages(rng, q, found)
    right = PAGES[q.page]
    kept = found and keep
    others = [p for p in pages if p != right]
    order = [right, *others][:3] if kept else others[:3]
    scores = sorted((round(rng.uniform(0.31, 0.94), 3) for _ in order), reverse=True)
    ranked: JsonValue = [{"score": s, "text": t} for s, t in zip(scores, order, strict=True)]
    answer = q.answer if kept and fact else rng.choice(WRONG_ANSWERS)
    if kept and rng.random() < 0.4:
        answer = f"{answer} Is there anything else I can help you with?"
    prompt = "Answer using only these help pages:\n\n" + "\n\n".join(order) + f"\n\nQuestion: {q.ask}"
    ms = rng.randint(1500, 2600) + (420 if side == "candidate" else 0)
    events = (
        ToolEvent(tool="search_pages", args={"query": q.ask, "limit": 5}, result=list(pages)),
        step("retrieve", list(pages)),
        step("rerank", ranked),
        model_call(prompt, answer, ms - 300),
        step("answer", answer),
    )
    checks = (
        contains(0, "retrieve", right, list(pages)),
        contains(1, "rerank", right, ranked),
        contains(2, "answer", q.fact, answer),
    )
    return finished(TrialKey(side=side, case_id=q.id, trial=trial), answer, events, checks, ms)


def _shop_trials(side: Side, questions: tuple[Question, ...], count: int, seed: int = 11) -> list[Trial]:
    rng = Random(f"{seed}{side}")
    trials: list[Trial] = []
    for q in questions:
        for t in range(count):
            lost = side == "candidate" and t >= 3 - RERANK_LOST.get(q.id, 0)
            old_miss = side == "base" and q.id == "colour-swap"
            slip = q.id == "points-expiry" and t == 1
            trials.append(_shop_trial(rng, side, q, t, keep=not lost, fact=not (old_miss or slip)))
    return trials


def rerank_broke() -> Run:
    trials = [t for side in SIDES for t in _shop_trials(side, QUESTIONS, 3)]
    limited = ("candidate", "gift-card-expiry", 2)
    trials = [
        rate_limited(t.key.side, t.key.case_id, t.key.trial, t.events[:3])
        if (t.key.side, t.key.case_id, t.key.trial) == limited
        else t
        for t in trials
    ]
    return make_run(
        "20261220-093144-rerank",
        [_shop_case(q) for q in QUESTIONS],
        trials,
        steps=SHOP_STEPS,
        allowed_drop=5,
        command="python -m shop.ask",
    )


def single() -> Run:
    questions = QUESTIONS[:12]
    return make_run(
        "20261220-093144-single",
        [_shop_case(q) for q in questions],
        _shop_trials("candidate", questions, 3),
        steps=SHOP_STEPS,
        versions=(NEW.model_copy(update={"dirty": False}),),
        command="python -m shop.ask",
    )


def _invoice(rng: Random, key: TrialKey, total: int, miss: float) -> Trial:
    wrong = rng.random() < miss
    output: JsonValue = {
        "invoice": f"INV-{total % 977:04d}",
        "date": "2026-11-0" + str(total % 9 + 1),
        "currency": "INR",
        "total": total + (900 if wrong else 0),
        "lines": [{"item": "Consulting", "amount": total - 1200}, {"item": "Travel", "amount": 1200}],
    }
    check = CheckResult(
        index=0,
        step="output",
        kind="items",
        name="items",
        status="failed" if wrong else "passed",
        detail=f"1 item missing: total {total}" if wrong else "",
        counts=Counts(matched=4 if wrong else 5, extra=int(wrong), missed=int(wrong)),
    )
    call = model_call(
        "Read this invoice and return its fields as JSON. " * 20, str(output), rng.randint(700, 1400)
    )
    return finished(key, output, (call,), (check,), rng.randint(900, 1600))


def passing() -> Run:
    rng = Random(5)
    totals = {f"invoice-{n:02d}": 4000 + n * 1310 for n in range(1, 17)}
    cases = [
        Case(id=k, input={"file": f"{k}.txt"}, checks=(spec("items", ["total", str(v)]),), tags=("invoice",))
        for k, v in totals.items()
    ]
    trials = [
        _invoice(rng, TrialKey(side=side, case_id=k, trial=t), v, 0.09 if side == "base" else 0.05)
        for side in SIDES
        for k, v in totals.items()
        for t in range(4)
    ]
    versions = (
        OLD.model_copy(update={"label": "v2.3.0"}),
        NEW.model_copy(update={"env": {"MODEL": "gemini-3-flash"}}),
    )
    return make_run(
        "20261220-093144-pass", cases, trials, versions=versions, count=4, command="node extract.js"
    )


def _agent_trial(rng: Random, side: Side, case_id: str, trial: int, miss: float) -> Trial:
    order = f"A{rng.randint(1000, 9999)}"
    wrong = rng.random() < miss
    plan = ["look up the order", "check the refund rules", "refund or explain"]
    tool = "send_email" if wrong else "refund_order"
    reply = (
        "I have asked a colleague to look at this." if wrong else f"Order {order} is refunded: 1,499 rupees."
    )
    events = (
        step("plan", list(plan)),
        ToolEvent(
            tool="get_order", args={"id": order}, result={"id": order, "total": 1499, "state": "delivered"}
        ),
        ToolEvent(tool=tool, args={"id": order}, result="ok"),
        step("act", ["get_order", tool]),
        model_call(f"Order {order} was delivered broken. " * 12, reply, rng.randint(800, 1500)),
        step("reply", reply),
    )
    checks = (
        contains(0, "act", "refund_order", ["get_order", tool]),
        contains(1, "reply", "refunded", reply),
    )
    return finished(
        TrialKey(side=side, case_id=case_id, trial=trial), reply, events, checks, rng.randint(1800, 3900)
    )


AGENT_CASES = (
    "broken-mug",
    "late-parcel",
    "wrong-item",
    "double-order",
    "missing-lid",
    "torn-box",
    "wrong-colour",
    "lost",
)


def _agent(run_id: str, miss: dict[Side, float], errors: dict[Side, float], seed: int) -> Run:
    rng = Random(seed)
    cases = [
        Case(
            id=name,
            input={"message": f"Hi, about my order: {name.replace('-', ' ')}. Can you sort this out?"},
            checks=(spec("contains", "refund_order", "act"), spec("contains", "refunded", "reply")),
            tags=("refund",),
        )
        for name in AGENT_CASES
    ]
    trials = [
        rate_limited(side, name, t)
        if rng.random() < errors[side]
        else _agent_trial(rng, side, name, t, miss[side])
        for side in SIDES
        for name in AGENT_CASES
        for t in range(3)
    ]
    return make_run(run_id, cases, trials, steps=("plan", "act", "reply"), command="python agent.py")


def warning() -> Run:
    return _agent("20261220-093144-warn", {"base": 0.1, "candidate": 0.25}, {"base": 0, "candidate": 0.04}, 4)


def invalid() -> Run:
    return _agent(
        "20261220-093144-invalid", {"base": 0.1, "candidate": 0.1}, {"base": 0.05, "candidate": 0.45}, 8
    )


def one_case() -> Run:
    question = QUESTIONS[0]
    trials = [t for side in SIDES for t in _shop_trials(side, (question,), 3)]
    return make_run("20261220-093144-one", [_shop_case(question)], trials, steps=SHOP_STEPS, recorded=False)


def large() -> Run:
    """200 cases, 5 runs each on two versions. Not kept as JSON because of its size."""
    questions = tuple(q._replace(id=f"{q.id}-{n}") for n in range(9) for q in QUESTIONS)[:200]
    trials = [t for side in SIDES for t in _shop_trials(side, questions, 5)]
    versions = (OLD, VersionInfo(side="candidate", label="feature/reranker-v2", commit="1c9e04bb27d1"))
    cases = [_shop_case(q) for q in questions]
    return make_run("20261220-093144-large", cases, trials, steps=SHOP_STEPS, versions=versions, count=5)


SCENARIOS: dict[str, Callable[[], Run]] = {
    "rerank-broke": rerank_broke,
    "pass": passing,
    "warn": warning,
    "invalid": invalid,
    "single": single,
    "one-case": one_case,
    "nasty": nasty,
}
