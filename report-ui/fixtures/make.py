"""Sample reports for development and tests, built from the real models and analysis.

uv run --no-sync python report-ui/fixtures/make.py                    # rewrites fixtures/*.json
uv run --no-sync python report-ui/fixtures/make.py --only-html DIR    # renders them, and a very large one
"""

from __future__ import annotations

import argparse
from pathlib import Path

from scenarios import SCENARIOS, large

from regressa.analysis import analyse
from regressa.analysis.models import ReportData
from regressa.records import Run
from regressa.report import write

HERE = Path(__file__).parent


def report(run: Run) -> ReportData:
    return ReportData(
        generated_at="2026-12-20T09:42:10+00:00", regressa_version="0.1.0", run=run, analysis=analyse(run)
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--only-html", type=Path, metavar="DIR", help="render pages and leave the JSON alone")
    folder: Path | None = parser.parse_args().only_html
    if folder:
        for name, build in {**SCENARIOS, "large": large}.items():
            write(report(build()), folder / f"{name}.html")
        return
    for name, build in SCENARIOS.items():
        path = HERE / f"{name}.json"
        path.write_text(report(build()).model_dump_json() + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
