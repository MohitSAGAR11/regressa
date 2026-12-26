"""Every YAML example in the docs is accepted as it is written."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from regressa.config.loader import load_project

ROOT = Path(__file__).parents[2]
PAGES = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
BLOCK = re.compile(r"^```yaml\n(.*?)^```", re.MULTILINE | re.DOTALL)
CASE = [{"id": "x", "input": "x", "checks": [{"contains": "x"}]}]

EXAMPLES = [
    pytest.param(match[1], id=f"{page.name}:{page.read_text('utf-8')[: match.start()].count(chr(10)) + 1}")
    for page in PAGES
    for match in BLOCK.finditer(page.read_text("utf-8"))
]


def files(example: Any) -> tuple[dict[str, Any], Any]:
    """The config and cases that put an example in its place."""
    if isinstance(example, dict):
        return {**example, "cases": "cases.yaml"}, CASE
    cases = example if "id" in example[0] else [{"id": "x", "input": "x", "checks": example}]
    steps = dict.fromkeys(check["at"] for case in cases for check in case["checks"] if "at" in check)
    config = {"app": {"run": "x"}, "judge": {"model": "x"}, "cases": "cases.yaml", "steps": list(steps)}
    return config, cases


@pytest.mark.parametrize("text", EXAMPLES)
def test_example_loads(text: str, tmp_path: Path) -> None:
    example = yaml.safe_load(text)
    if isinstance(example, dict) and "jobs" in example:
        return
    config, cases = files(example)
    for case in cases:
        if "workspace" in case:
            (tmp_path / case["workspace"]).mkdir(parents=True)
    (tmp_path / "regressa.yaml").write_text(yaml.safe_dump(config), "utf-8")
    (tmp_path / "cases.yaml").write_text(yaml.safe_dump(cases), "utf-8")
    assert load_project(tmp_path).cases


def test_links_between_pages_work() -> None:
    for page in PAGES:
        for target, anchor in re.findall(r"\]\((?!http)([^)#]*)#?([^)]*)\)", page.read_text("utf-8")):
            linked = (page.parent / target).resolve() if target else page
            assert linked.is_file(), f"{page.name} links to {target}"
            headings = re.findall(r"^#+ (.+)$", linked.read_text("utf-8"), re.MULTILINE)
            assert not anchor or anchor in {h.lower().replace(" ", "-") for h in headings}, anchor
