"""Checks out old versions with `git worktree`, in a cache away from every project.

Inside the project, an old version would find the current one's packages and settings in the
folders above it, and the project's own tools would pick up the old version's files.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

from regressa.apps.command import to_reply
from regressa.apps.environment import build_env, redactor
from regressa.apps.placeholders import fill, host_places
from regressa.apps.process import Processes, remove_tree
from regressa.config.models import Project
from regressa.errors import AppError, VersionError
from regressa.records import Side, VersionInfo
from regressa.versions.base import ReadyVersion
from regressa.versions.cache import checkouts_folder
from regressa.versions.locks import claim, is_claimed, locked, release

SETUP_SECONDS = 1800.0
WORKING_COPY = "working copy"
# Git sets these for hooks. Left in place, our commands would act on the user's index.
_HOOK_VARIABLES = frozenset(
    {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"}
)
_PLAIN = ("-c", "core.hooksPath=/dev/null", "-c", "core.longpaths=true", "-c", "advice.detachedHead=false")
# Once for a folder that was deleted, twice for the lock git leaves when it is interrupted.
_FORCE = ("--force", "--force")


class _GitFailed(VersionError):
    pass


def prepare(
    project: Project,
    *,
    side: Side,
    ref: str | None,
    env: dict[str, str],
    setup_working_copy: bool = False,
) -> ReadyVersion:
    """A version ready to run. `ref` None is the code as it is now, used in place."""
    if ref is None:
        ready = _working_copy(project, side, env)
        if setup_working_copy:
            _set_up(ready, project)
        return ready
    root, prefix = _repository(project.root)
    commit = _resolve(root, ref)
    checkout = _checkouts(root) / f"{commit[:12]}-{_fingerprint(project, prefix)}"
    checkout.parent.mkdir(parents=True, exist_ok=True)
    marker = _marker(checkout)
    with locked(checkout, SETUP_SECONDS):
        complete = marker.is_file() and _is_intact(checkout, commit)
        if not complete:
            marker.unlink(missing_ok=True)
            _check_out(root, checkout, commit)
            _add_submodules(checkout, ref)
        info = VersionInfo(side=side, label=ref, commit=commit, env=env)
        ready = _ready(info, checkout, prefix, project)
        if not complete:
            _set_up(ready, project)
            marker.touch()
        claim(checkout)
    return ready


def clean(project: Project) -> int:
    """Removes this repository's checkouts from the cache, and says how many. Leaves out those
    that another Regressa is using."""
    root, _ = _repository(project.root)
    folder = _checkouts(root)
    found = {path for path in folder.glob("*-*") if path.is_dir()} | _registered(root, folder)
    return sum(_remove(root, checkout) for checkout in sorted(found))


def _registered(root: Path, folder: Path) -> set[Path]:
    """Checkouts git still knows, also when their folder was deleted."""
    lines = _git(root, "worktree", "list", "--porcelain").split("\n")
    paths = (Path(line.removeprefix("worktree ")).resolve() for line in lines if line.startswith("worktree "))
    return {path for path in paths if path.parent == folder}


def _remove(root: Path, checkout: Path) -> bool:
    release(checkout)
    try:
        with locked(checkout, seconds=0):
            if is_claimed(checkout):
                return False
            _marker(checkout).unlink(missing_ok=True)
            # Deleted by us, not by git: on Windows `git worktree remove` follows junctions and
            # would empty a node_modules folder that `app.setup` linked to the user's own.
            remove_tree(checkout)
            if checkout.exists():
                return False
            with suppress(_GitFailed):  # Git may have forgotten it already.
                _git(root, "worktree", "remove", *_FORCE, str(checkout))
    except VersionError:  # Being prepared at this moment.
        return False
    return True


def _working_copy(project: Project, side: Side, env: dict[str, str]) -> ReadyVersion:
    info = VersionInfo(side=side, label=WORKING_COPY, env=env)
    try:
        root, prefix = _repository(project.root)
    except VersionError:  # Testing the current code needs no git.
        return _ready(info, project.root.resolve(), "", project)
    data = f"{prefix}{project.data_dir.name}"
    # Without the flag, git may refresh the user's index.
    changes = _git(root, "--no-optional-locks", "status", "--porcelain", "--", ".", f":(exclude,top){data}")
    try:
        commit = _git(root, "rev-parse", "--verify", "HEAD")
    except _GitFailed:  # A repository without commits.
        commit = None
    info = info.model_copy(update={"commit": commit, "dirty": bool(changes)})
    return _ready(info, root, prefix, project)


def _repository(folder: Path) -> tuple[Path, str]:
    """(root, path from there to `folder`). Git works out the second, because comparing
    paths fails for links and for Windows short names such as `MOHIT-~1`."""
    try:
        root, _, prefix = _git(folder, "rev-parse", "--show-toplevel", "--show-prefix").partition("\n")
    except _GitFailed as err:
        raise VersionError(f"{folder} is not in a git repository that can be used: {err}") from err
    return Path(root).resolve(), prefix


def _resolve(root: Path, ref: str) -> str:
    # The second is for CI, where only the branch being tested exists locally.
    for name in (ref, f"origin/{ref}"):
        if not name or name.startswith("-"):
            continue
        try:
            return _git(root, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
        except _GitFailed:
            continue
    raise VersionError(
        f"no branch, tag or commit named `{ref}`; if it exists on the server, fetch it first "
        "(in GitHub Actions: actions/checkout with `fetch-depth: 0`)"
    )


def _checkouts(root: Path) -> Path:
    """The same for every folder and linked worktree of one repository."""
    common = Path(_git(root, "rev-parse", "--git-common-dir"))
    return checkouts_folder(root, (root / common).resolve())


def _marker(checkout: Path) -> Path:
    """Exists once the checkout and its setup are complete."""
    return checkout.with_name(f"{checkout.name}.ready")


def _is_intact(checkout: Path, commit: str) -> bool:
    if not (checkout / ".git").is_file():  # Git would look in the folders above.
        return False
    try:
        return _git(checkout, "rev-parse", "HEAD") == commit
    except _GitFailed:
        return False


def _check_out(root: Path, checkout: Path, commit: str) -> None:
    if is_claimed(checkout):
        raise VersionError(f"{checkout} is damaged, and another Regressa is using it; try again later")
    remove_tree(checkout)
    if checkout.exists():
        raise VersionError(f"could not replace {checkout}; close programs that use it and delete it")
    _git(root, *_PLAIN, "worktree", "add", "--quiet", *_FORCE, "--detach", str(checkout), commit)


def _add_submodules(checkout: Path, ref: str) -> None:
    if not (checkout / ".gitmodules").is_file():
        return
    try:
        # What `--init` does, except that it writes to the config the user's own checkout shares.
        _git(checkout, *_PLAIN, "-c", "submodule.active=.", "submodule", "update", "--quiet", "--recursive")
    except _GitFailed as err:
        raise VersionError(f"could not get the submodules of `{ref}`: {err}") from err


def _ready(info: VersionInfo, checkout: Path, prefix: str, project: Project) -> ReadyVersion:
    wanted = f"{prefix}{project.config.app.cwd}" if project.config.app.cwd != "." else prefix or "."
    # Normalised as text first: the config's own folder may not exist in an old version.
    cwd = Path(os.path.normpath(checkout / prefix / project.config.app.cwd)).resolve()
    if not cwd.is_relative_to(checkout):
        raise VersionError(f"app.cwd leads to {cwd}, which is outside the repository")
    if not cwd.is_dir():
        raise VersionError(
            f"the folder `{wanted.strip('/')}` does not exist in {info.label}; set `app.cwd` to a folder "
            "that both versions have, such as `..`"
        )
    return ReadyVersion(info=info, checkout=checkout, cwd=cwd)


def _fingerprint(project: Project, prefix: str) -> str:
    """Different for each setup, so that two configs in one repository do not share a checkout."""
    app = project.config.app
    text = "\n".join((prefix, app.cwd, app.setup or ""))
    return hashlib.sha256(text.encode()).hexdigest()[:6]


def _set_up(ready: ReadyVersion, project: Project) -> None:
    command = project.config.app.setup
    if command is None:
        return
    clean = redactor(project.config)
    try:
        done = Processes(clean).run(
            fill(command, host_places(ready, project)),
            cwd=ready.cwd,
            env=build_env(ready, project, {}),
            seconds=SETUP_SECONDS,
        )
    except AppError as err:
        raise VersionError(f"app.setup failed in {ready.info.label}: {err}") from err
    if done.code != 0:
        raise VersionError(f"app.setup failed in {ready.info.label}: {to_reply(done, clean).error}")


def _git(folder: Path, *args: str) -> str:
    env: Mapping[str, str] = {k: v for k, v in os.environ.items() if k.upper() not in _HOOK_VARIABLES}
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=folder,
            env={**env, "GIT_TERMINAL_PROMPT": "0"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as err:
        raise VersionError("git was not found; install it to compare versions") from err
    if done.returncode != 0:
        raise _GitFailed(done.stderr.strip() or f"git {args[0]} failed")
    return done.stdout.strip()
