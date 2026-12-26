"""The HTML report: one safe file, whatever an app wrote, and types that match the models."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from pydantic import JsonValue

from regressa.analysis.models import Analysis, CaseChange, Change, ReportData, Verdict
from regressa.config.models import AppConfig, Case, CheckSpec, Config
from regressa.errors import RegressaError
from regressa.records import Run, Trial, TrialKey, VersionInfo
from regressa.report import build, render, write

UI = Path(__file__).parents[2] / "report-ui"
ATTACK = "</script><img src=x onerror=alert(1)><!--<script>&lt;\u2028\u2029"


class Page(HTMLParser):
    """The tags of a page and the text inside its script and style tags."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.inside: list[tuple[str, dict[str, str | None], str]] = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data: str) -> None:
        if self.tags and self.cdata_elem in ("script", "style"):
            tag, attrs = self.tags[-1]
            self.inside.append((tag, attrs, data))

    def text_of(self, tag: str, **wanted: str) -> str:
        return "".join(
            text for name, attrs, text in self.inside if name == tag and wanted.items() <= attrs.items()
        )

    @property
    def data(self) -> Any:
        return json.loads(self.text_of("script", type="application/json"))


def report(output: JsonValue = "30 days", *, trials: int = 1) -> ReportData:
    run = Run(
        id="r1",
        created_at="2026-01-01T00:00:00+00:00",
        config=Config(app=AppConfig(run="x")),
        cases=(Case(id="one", input={"q": "hi"}, checks=(CheckSpec(kind="contains", arg="30"),)),),
        versions=(VersionInfo(side="candidate", label="working copy"),),
        trials=tuple(
            Trial(key=TrialKey(side="candidate", case_id="one", trial=n), status="ok", output=output)
            for n in range(trials)
        ),
    )
    case = CaseChange(
        case_id="one",
        must_pass=False,
        base_passed=0,
        base_total=0,
        candidate_passed=1,
        candidate_total=1,
        outcome="unknown",
    )
    analysis = Analysis(
        score_name="pass_rate",
        score=Change(candidate=1),
        cases=(case,),
        steps=(),
        metrics={},
        errored={"candidate": 0},
        verdict=Verdict(result="PASS", reasons=("fine",), exit_code=0),
    )
    return ReportData(
        generated_at="2026-01-01T00:00:00+00:00", regressa_version="0", run=run, analysis=analysis
    )


def shown_output(data: ReportData) -> Any:
    return Page(render(data)).data["run"]["trials"][0]["output"]


def test_embeds_exactly_the_data() -> None:
    data = report({"text": "é 日本語 👩‍👩‍👧", "n": [1, 2.5, None, True]})
    assert ReportData.model_validate(Page(render(data)).data) == data


def test_hostile_text_cannot_leave_its_tag() -> None:
    plain, hostile = Page(render(report())), Page(render(report({ATTACK: ATTACK})))
    assert [tag for tag, _ in hostile.tags] == [tag for tag, _ in plain.tags]
    assert hostile.data["run"]["trials"][0]["output"] == {ATTACK: ATTACK}
    raw = hostile.text_of("script", type="application/json")
    assert not re.search("[<>&\u2028\u2029]", raw)


def test_the_placeholder_in_an_answer_is_only_text() -> None:
    assert shown_output(report(build.PLACEHOLDER)) == build.PLACEHOLDER


@pytest.mark.parametrize(
    ("output", "shown"),
    [
        (float("nan"), "nan"),
        (float("-inf"), "-inf"),
        (12345678901234567890, "12345678901234567890"),
        (2**53 - 1, 2**53 - 1),
        (True, True),
    ],
)
def test_numbers_a_browser_would_change_become_text(output: JsonValue, shown: JsonValue) -> None:
    assert shown_output(report(output)) == shown


def test_half_an_emoji_does_not_stop_the_report(tmp_path: Path) -> None:
    path = write(report("broken \ud83d end"), tmp_path / "r.html")
    assert "broken \\ud83d end" in path.read_text(encoding="utf-8")


def test_long_text_is_cut_and_says_so() -> None:
    cap = build.STRING_CAPS[0]
    assert shown_output(report("a" * cap)) == "a" * cap
    assert shown_output(report("a" * (cap + 1234))) == "a" * cap + "\n[cut, 1,234 more characters]"


def test_very_large_runs_are_cut_shorter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build, "MAX_CHARS", 60_000)
    html = render(report("a" * 19_000, trials=10))
    output = Page(html).data["run"]["trials"][9]["output"]
    assert output == "a" * 5_000 + "\n[cut, 14,000 more characters]"


def test_writes_a_new_folder(tmp_path: Path) -> None:
    path = tmp_path / "new" / "report.html"
    assert write(report("é"), path) == path
    assert path.read_text(encoding="utf-8") == render(report("é"))


def test_explains_a_missing_or_wrong_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(build, "TEMPLATE", tmp_path / "template.html")
    with pytest.raises(RegressaError, match="npm run build"):
        render(report())
    build.TEMPLATE.write_text("<html></html>", encoding="utf-8")
    with pytest.raises(RegressaError, match=build.PLACEHOLDER):
        render(report())


def test_the_page_is_one_file_that_runs_only_its_own_script() -> None:
    html = build.TEMPLATE.read_text(encoding="utf-8")
    page = Page(html)
    assert len(html.encode()) < 400_000
    assert not any({"src", "href", "action"} & attrs.keys() for _, attrs in page.tags)
    policy = next(a["content"] or "" for tag, a in page.tags if tag == "meta" and "http-equiv" in a)
    assert "default-src 'none'" in policy
    assert "unsafe" not in policy and "http" not in policy
    for tag, wanted in (("script", {"type": "module"}), ("style", {})):
        digest = hashlib.sha256(page.text_of(tag, **wanted).encode()).digest()
        assert f"{tag}-src 'sha256-{base64.b64encode(digest).decode()}'" in policy


def test_typescript_types_match_the_models() -> None:
    script = UI / "fixtures" / "make_types.py"
    spec = importlib.util.spec_from_file_location("make_types", script)
    assert spec and spec.loader
    make_types = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(make_types)
    written = make_types.TARGET.read_text(encoding="utf-8")
    assert written == make_types.render_types(), f"run `uv run python {script.relative_to(UI.parent)}`"


@pytest.mark.parametrize("path", sorted((UI / "fixtures").glob("*.json")), ids=lambda path: path.stem)
def test_sample_reports_match_the_models(path: Path) -> None:
    """They are typed as ReportData in the page's own tests. If this fails, run fixtures/make.py."""
    data = ReportData.model_validate_json(path.read_text(encoding="utf-8"))
    assert Page(render(data)).data["run"]["id"] == data.run.id
