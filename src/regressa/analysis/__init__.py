"""Answers "did it get worse, and where?" from a stored run."""

from regressa.analysis.models import Analysis
from regressa.records import Run

__all__ = ["NEVER", "analyse"]

NEVER = 1.0
"""`smallest_detectable_drop` when not even a total collapse would be caught. A real answer is below 1."""


def analyse(run: Run) -> Analysis:
    """Everything the report and the gate need. The same run always gives the same answer.

    Loaded on first use: the gate imports the models from this package while
    the analysis imports the gate, and NumPy is slow to load for commands that
    analyse nothing.
    """
    from regressa.analysis.compare import analyse as analyse_run

    return analyse_run(run)
