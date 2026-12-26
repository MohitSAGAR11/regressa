"""The `regressa` command."""

from __future__ import annotations

import signal
import sys
import tempfile
import traceback
import webbrowser
from pathlib import Path
from typing import Annotated

import typer

from regressa import __version__, demo, session, starter
from regressa.config.loader import CONFIG_NAME, load_project
from regressa.errors import RegressaError
from regressa.gate.summary import markdown, terminal
from regressa.labelling import ask_labels, calibration_text
from regressa.versions.worktree import clean as clean_versions

app = typer.Typer(
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
    help="Find out if your AI app got worse, and which step broke.",
)

INTERRUPTED = 130
USAGE_ERROR = 3

ConfigOption = Annotated[
    Path, typer.Option("--config", "-c", help="Config file, or the folder that holds it.")
]
TrialsOption = Annotated[int | None, typer.Option(min=1, max=100, help="Runs per case, over the config's.")]
CaseOption = Annotated[list[str] | None, typer.Option("--case", help="Only this case. Repeatable.")]
TagOption = Annotated[list[str] | None, typer.Option("--tag", help="Only cases with this tag. Repeatable.")]
ResumeOption = Annotated[
    bool, typer.Option(help="Continue the last run: only trials that are missing or hit an outage.")
]
SetupOption = Annotated[
    bool, typer.Option("--setup", help="Run app.setup in the working copy too, as CI needs.")
]
ReplayOption = Annotated[
    bool, typer.Option(help="Answer model calls from recordings. Free, and fails on a changed prompt.")
]
SummaryOption = Annotated[
    Path | None, typer.Option(help="Also write the result as Markdown, for a pull request.")
]
HtmlOption = Annotated[Path | None, typer.Option(help="Where to write the report.")]


def _pairs(values: list[str] | None, flag: str) -> dict[str, str]:
    pairs = [value.partition("=") for value in values or []]
    for name, equals, _ in pairs:
        if not equals or not name:
            raise RegressaError(f"{flag} must look like NAME=value")
    return {name: value for name, _, value in pairs}


def _finish(outcome: session.Outcome, summary: Path | None) -> None:
    typer.echo(terminal(outcome.analysis, outcome.run))
    typer.echo(f"\nReport: {outcome.report}")
    if summary:
        summary.parent.mkdir(parents=True, exist_ok=True)
        summary.write_text(markdown(outcome.analysis, outcome.run), encoding="utf-8")
    if outcome.stopped:
        _say(f"\nStopped early: {outcome.stopped}.\nFinished runs are kept; continue with --resume.")
    raise typer.Exit(outcome.analysis.verdict.exit_code)


def _execute(config: Path, plan: session.Plan) -> session.Outcome:
    project = load_project(config)
    try:
        return session.execute(project, plan, say=_say)
    except KeyboardInterrupt:
        _say("\nStopped. Finished runs are kept; continue with --resume.")
        raise typer.Exit(INTERRUPTED) from None


@app.command()
def init(
    folder: Annotated[Path, typer.Argument(help="Your project.")] = Path(),
    run: Annotated[str | None, typer.Option(help="Command that answers one case.")] = None,
    url: Annotated[str | None, typer.Option(help="Address that answers one case.")] = None,
    start: Annotated[str | None, typer.Option(help="With --url: command that starts the server.")] = None,
    function: Annotated[str | None, typer.Option(help="Python function, as package.module:name.")] = None,
) -> None:
    """Write a config and sample cases for your app."""
    chosen = starter.choose(run=run, url=url, function=function, start=start, ask=sys.stdin.isatty())
    for path in starter.write(folder, chosen):
        typer.echo(f"wrote {path}")
    typer.echo("\nNext: put a few real questions in cases/first.yaml, then `regressa run`.")


@app.command()
def validate(config: ConfigOption = Path()) -> None:
    """Check the config and every case without running anything."""
    project = load_project(config)
    checks = sum(len(case.checks) for case in project.cases)
    typer.echo(f"{len(project.cases)} cases with {checks} checks, all valid.")


@app.command()
def run(
    config: ConfigOption = Path(),
    trials: TrialsOption = None,
    case: CaseOption = None,
    tag: TagOption = None,
    resume: ResumeOption = False,
    replay: ReplayOption = False,
    setup: SetupOption = False,
    summary: SummaryOption = None,
    html: HtmlOption = None,
) -> None:
    """Test the code as it is now."""
    plan = session.Plan(
        candidate=session.Wanted(ref=None),
        trials=trials,
        case_ids=tuple(case or ()),
        tags=tuple(tag or ()),
        resume=resume,
        replay=replay,
        setup_working_copy=setup,
        html=html,
    )
    _finish(_execute(config, plan), summary)


@app.command()
def compare(
    base: Annotated[str, typer.Argument(help="Old version: a branch, tag or commit.")],
    candidate: Annotated[
        str | None, typer.Argument(help="New version; the code as it is now by default.")
    ] = None,
    config: ConfigOption = Path(),
    base_env: Annotated[
        list[str] | None, typer.Option(help="NAME=value for the old version only. Repeatable.")
    ] = None,
    candidate_env: Annotated[
        list[str] | None, typer.Option(help="NAME=value for the new version only. Repeatable.")
    ] = None,
    trials: TrialsOption = None,
    case: CaseOption = None,
    tag: TagOption = None,
    resume: ResumeOption = False,
    replay: ReplayOption = False,
    setup: SetupOption = False,
    summary: SummaryOption = None,
    html: HtmlOption = None,
) -> None:
    """Run the old and the new version on the same cases.

    Exit code 0: not worse, or not provably. 1: worse. 2: too little of it worked to tell.
    3: something is set up wrong.
    """
    plan = session.Plan(
        base=session.Wanted(ref=base, env=_pairs(base_env, "--base-env")),
        candidate=session.Wanted(ref=candidate, env=_pairs(candidate_env, "--candidate-env")),
        trials=trials,
        case_ids=tuple(case or ()),
        tags=tuple(tag or ()),
        resume=resume,
        replay=replay,
        setup_working_copy=setup,
        html=html,
    )
    _finish(_execute(config, plan), summary)


@app.command()
def report(
    run_id: Annotated[str | None, typer.Argument(help="Run to show; the last one by default.")] = None,
    config: ConfigOption = Path(),
    html: HtmlOption = None,
    open_it: Annotated[bool, typer.Option("--open/--no-open", help="Open it in the browser.")] = True,
) -> None:
    """Show a finished run as one HTML file."""
    outcome = session.reopen(load_project(config), run_id, html)
    typer.echo(f"Report: {outcome.report}")
    if open_it:
        webbrowser.open(outcome.report.as_uri())


@app.command()
def rescore(
    run_id: Annotated[str | None, typer.Argument(help="Run to score; the last one by default.")] = None,
    config: ConfigOption = Path(),
    html: HtmlOption = None,
) -> None:
    """Apply the checks as they are now to a stored run, without running the app."""
    _finish(session.rescore(load_project(config), run_id, html, say=_say), None)


@app.command()
def label(
    run_id: Annotated[str | None, typer.Argument(help="Run to label; the last one by default.")] = None,
    count: Annotated[int, typer.Option(min=1, help="How many answers to show.")] = 20,
    config: ConfigOption = Path(),
) -> None:
    """Answer the judge's questions yourself, without seeing what it said."""
    ask_labels(load_project(config), run_id, count, prompt=typer.prompt, say=typer.echo)


@app.command()
def calibrate(config: ConfigOption = Path()) -> None:
    """How often the judge agrees with your labels, over all runs."""
    typer.echo(calibration_text(load_project(config)))


@app.command()
def clean(config: ConfigOption = Path()) -> None:
    """Delete this project's checked-out versions, which can be large. Results are kept."""
    count = clean_versions(load_project(config))
    typer.echo(f"removed {count} checked-out {'version' if count == 1 else 'versions'}")


@app.command(name="demo")
def demo_command(
    name: Annotated[str, typer.Argument(help="shop, support or agent.")] = "shop",
    folder: Annotated[Path | None, typer.Option(help="Where to create it; a temporary folder.")] = None,
    open_it: Annotated[bool, typer.Option("--open/--no-open", help="Open the report.")] = True,
) -> None:
    """Watch a small app break and be caught. Works offline and needs no key."""
    chosen = demo.find(name)
    target = folder or Path(tempfile.mkdtemp(prefix=f"regressa-{name}-"))
    if folder and folder.exists() and any(folder.iterdir()):
        raise RegressaError(f"{folder} is not empty")
    target.mkdir(parents=True, exist_ok=True)
    demo.create(chosen, target)
    typer.echo(f"Created an app that {chosen.summary} in {target}")
    typer.echo("Its last commit broke something. Running: regressa compare before after\n")
    plan = session.Plan(base=session.Wanted(ref="before"), candidate=session.Wanted(ref="after"))
    outcome = _execute(target, plan)
    typer.echo(terminal(outcome.analysis, outcome.run))
    typer.echo(f"\nReport: {outcome.report}\nThe app and its {CONFIG_NAME} are in {target}")
    if open_it:
        webbrowser.open(outcome.report.as_uri())


def _version(show: bool) -> None:
    if show:
        typer.echo(__version__)
        raise typer.Exit


@app.callback()
def options(
    version: Annotated[
        bool, typer.Option("--version", callback=_version, is_eager=True, help="Print the version.")
    ] = False,
) -> None:
    pass


def _say(message: str) -> None:
    """Progress goes to stderr, so stdout holds only the result."""
    typer.echo(message, err=True)


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:  # Windows consoles may not be UTF-8, and model text is anything.
            reconfigure(errors="replace")
    for name in ("SIGTERM", "SIGHUP"):  # Like Ctrl+C, so that no server is left running.
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), signal.default_int_handler)
    sys.exit(_run())


def _run() -> int:
    """The exit code. 1 and 2 are verdicts, so no mistake or crash may end with them."""
    try:
        return int(app(standalone_mode=False) or 0)
    except RegressaError as err:
        typer.echo(f"error: {err}", err=True)
        return USAGE_ERROR
    except (KeyboardInterrupt, typer.Abort):
        typer.echo("stopped", err=True)
        return INTERRUPTED
    except Exception as err:
        show = getattr(err, "show", None)  # A wrong option. Typer may bring its own copy of Click.
        if show is not None:
            show()
        else:
            traceback.print_exc()
        return USAGE_ERROR


if __name__ == "__main__":
    main()
