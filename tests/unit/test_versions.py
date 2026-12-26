"""Old versions come from git worktrees, and the user's checkout is never touched."""

import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from regressa.apps.process import kill_tree, remove_tree
from regressa.config.models import AppConfig, Case, CheckSpec, Config, Project
from regressa.errors import ConfigError, VersionError
from regressa.versions import worktree
from regressa.versions.base import ReadyVersion
from regressa.versions.cache import cache_folder
from regressa.versions.locks import locked
from regressa.versions.worktree import clean, prepare

CASE = Case(id="one", input=1, checks=(CheckSpec(kind="contains", arg="x"),))
COUNT = "{python} -c \"open('count', 'a').write('x')\""


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=folder, capture_output=True, text=True, check=True)
    return done.stdout.strip()


@pytest.fixture(autouse=True)
def own_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No settings from this machine, and no repository above the temporary folder."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve().parent))
    monkeypatch.setenv("REGRESSA_CACHE", str(tmp_path / "cache"))
    for name in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM"):
        monkeypatch.setenv(name, os.devnull)


@pytest.fixture
def repo(template: Path, tmp_path: Path) -> Path:
    return Path(shutil.copytree(template, tmp_path / "my repo"))


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Two commits tagged v1 and v2, with the second checked out on `main`."""
    folder = tmp_path_factory.mktemp("template")
    git(folder, "init", "--quiet", "--initial-branch=main")
    git(folder, "config", "user.name", "Test")
    git(folder, "config", "user.email", "test@example.invalid")
    git(folder, "config", "commit.gpgsign", "false")
    for version in ("v1", "v2"):
        (folder / "app.txt").write_text(version)
        (folder / "sub").mkdir(exist_ok=True)
        (folder / "sub" / "file.txt").write_text(version)
        if version == "v2":
            (folder / "evals").mkdir()
            (folder / "evals" / "regressa.yaml").write_text("x")
        git(folder, "add", "--all")
        git(folder, "commit", "--quiet", "-m", version)
        git(folder, "tag", version)
    return folder


def project(root: Path, **app: Any) -> Project:
    return Project(root=root, config=Config(app=AppConfig(run="x", **app)), cases=(CASE,))


def old(project: Project, ref: str = "v1", **options: Any) -> ReadyVersion:
    return prepare(project, side="base", ref=ref, env={}, **options)


def users_state(repo: Path) -> tuple[str, ...]:
    seen = (("status", "--porcelain"), ("branch", "-v"), ("stash", "list"), ("config", "--local", "--list"))
    return tuple(git(repo, *args) for args in seen)


def test_checks_out_the_old_version_beside_the_current_one(repo: Path) -> None:
    (repo / "app.txt").write_text("edited")
    (repo / "new.txt").write_text("untracked")
    before = users_state(repo)
    ready = old(project(repo))
    assert (ready.checkout / "app.txt").read_text() == "v1"
    assert ready.cwd == ready.checkout
    assert ready.checkout.name.startswith(git(repo, "rev-parse", "v1")[:12])
    assert ready.checkout.is_relative_to(cache_folder()) and not ready.checkout.is_relative_to(repo)
    assert ready.info.commit == git(repo, "rev-parse", "v1")
    assert (ready.info.label, ready.info.side, ready.info.dirty) == ("v1", "base", False)
    assert (repo / "app.txt").read_text() == "edited"
    assert before == users_state(repo)


def test_working_copy_is_used_in_place(repo: Path) -> None:
    ready = prepare(project(repo, setup=COUNT), side="candidate", ref=None, env={"MODEL": "m"})
    assert ready.checkout.samefile(repo) and ready.cwd.samefile(repo)
    assert ready.info.commit == git(repo, "rev-parse", "v2")
    assert (ready.info.label, ready.info.dirty, ready.info.env) == ("working copy", False, {"MODEL": "m"})
    assert not (repo / "count").exists()
    (repo / "app.txt").write_text("edited")
    ready = prepare(project(repo, setup=COUNT), side="candidate", ref=None, env={}, setup_working_copy=True)
    assert ready.info.dirty and (repo / "count").read_text() == "x"


def test_stored_runs_do_not_make_the_working_copy_dirty(repo: Path) -> None:
    (repo / ".regressa").mkdir()
    (repo / ".regressa" / "runs.db").touch()
    assert not prepare(project(repo), side="candidate", ref=None, env={}).info.dirty


def test_working_copy_needs_no_git(tmp_path: Path) -> None:
    ready = prepare(project(tmp_path), side="candidate", ref=None, env={})
    assert ready.checkout.samefile(tmp_path) and (ready.info.commit, ready.info.dirty) == (None, False)
    git(tmp_path, "init", "--quiet")
    assert prepare(project(tmp_path), side="candidate", ref=None, env={}).info.commit is None


def test_config_in_a_subfolder(repo: Path) -> None:
    ready = old(project(repo / "sub"))
    assert ready.cwd == ready.checkout / "sub" and (ready.cwd / "file.txt").read_text() == "v1"
    ready = old(project(repo / "evals", cwd="../sub"))
    assert ready.cwd == ready.checkout / "sub"
    current = prepare(project(repo / "evals", cwd=".."), side="candidate", ref=None, env={})
    assert current.cwd.samefile(repo)


@pytest.mark.skipif(sys.platform == "win32", reason="making links needs extra rights on Windows")
def test_project_reached_through_a_link(repo: Path, tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(repo, target_is_directory=True)
    ready = old(project(link / "sub"))
    assert (ready.cwd / "file.txt").read_text() == "v1"


def test_project_reached_through_a_short_name(repo: Path) -> None:
    if sys.platform != "win32":
        pytest.skip("only Windows has short names")
    import ctypes

    buffer = ctypes.create_unicode_buffer(500)
    ctypes.windll.kernel32.GetShortPathNameW(str(repo), buffer, 500)
    ready = old(project(Path(buffer.value) / "sub"))
    assert (ready.cwd / "file.txt").read_text() == "v1"


@pytest.mark.parametrize(
    ("folder", "cwd", "message"),
    [
        ("evals", ".", r"`evals` does not exist in v1; set `app.cwd`"),
        (".", "gone", r"`gone` does not exist in v1"),
        ("sub", "../..", "outside the repository"),
        (".", str(Path.home()), "outside the repository"),
    ],
)
def test_a_working_folder_that_cannot_be_used(repo: Path, folder: str, cwd: str, message: str) -> None:
    with pytest.raises(VersionError, match=message):
        old(project((repo / folder).resolve(), cwd=cwd))


@pytest.mark.parametrize("ref", ["nope", "--help", "-f", "", "v1:app.txt"])
def test_an_unknown_ref_is_explained(repo: Path, ref: str) -> None:
    with pytest.raises(VersionError, match="no branch, tag or commit"):
        old(project(repo), ref)


def test_falls_back_to_the_remote_branch(repo: Path, tmp_path: Path) -> None:
    git(repo, "branch", "feature", "v1")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "--quiet", str(repo), str(clone))
    assert old(project(clone), "feature").info.commit == git(repo, "rev-parse", "v1")


def test_a_folder_without_git_is_explained(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(VersionError, match="not in a git repository"):
        old(project(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(VersionError, match="git was not found"):
        old(project(tmp_path))


def test_setup_runs_once_per_commit(repo: Path) -> None:
    first = old(project(repo, setup=COUNT))
    assert old(project(repo, setup=COUNT)).checkout == first.checkout
    assert (first.checkout / "count").read_text() == "x"


def test_two_configs_in_one_repository_do_not_share_a_setup(repo: Path) -> None:
    ready = [
        old(project(repo, setup=COUNT)),
        old(project(repo, setup=COUNT + " ")),
        old(project(repo / "sub", setup=COUNT, cwd="..")),
        old(project(repo / "sub", setup=COUNT)),
    ]
    assert len({r.checkout for r in ready}) == 4 and len({r.checkout.parent for r in ready}) == 1
    assert [(r.cwd / "count").read_text() for r in ready] == ["x"] * 4


def test_a_failed_setup_is_explained_and_tried_again(repo: Path) -> None:
    fails_once = (
        "import os, pathlib, sys\n"
        "tried = pathlib.Path(__file__).with_name('tried')\n"
        "if tried.exists(): open('done', 'w'); sys.exit()\n"
        "tried.touch(); open('half', 'w'); sys.exit('package not found')"
    )
    (repo / "setup.py").write_text(fails_once)
    config = project(repo, setup="{python} {project}/setup.py")
    with pytest.raises(VersionError, match=r"app\.setup failed in v1: exit code 1: package not found"):
        old(config)
    checkout = old(config).checkout
    assert (checkout / "done").exists() and not (checkout / "half").exists()


def test_a_failed_setup_does_not_show_secrets(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NPM_TOKEN", "npm-0123456789abcdef")
    fails = "{python} -c \"import os, sys; sys.exit('denied: ' + os.environ['NPM_TOKEN'])\""
    with pytest.raises(VersionError, match=r"denied: \[secret\]"):
        old(project(repo, setup=fails, env=("NPM_TOKEN",)))


def test_setup_gets_only_listed_variables(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NPM_TOKEN", "listed")
    monkeypatch.setenv("OTHER_TOKEN", "unlisted")
    show = "import os; open('env', 'w').write(' '.join(k for k in os.environ if 'TOKEN' in k))"
    ready = old(project(repo, setup=f'{{python}} -c "{show}"', env=("NPM_TOKEN",)))
    assert (ready.checkout / "env").read_text() == "NPM_TOKEN"


@pytest.mark.parametrize("damage", ["delete", "empty", "unlink", "moved"])
def test_a_damaged_checkout_is_made_again(repo: Path, damage: str) -> None:
    config = project(repo, setup=COUNT)
    checkout = old(config).checkout
    if damage in ("delete", "empty"):
        shutil.rmtree(checkout)
    if damage == "empty":
        checkout.mkdir()
    if damage == "unlink":
        (checkout / ".git").unlink()
    if damage == "moved":
        git(checkout, "checkout", "--quiet", "--detach", "v2")
    again = old(config)
    assert again.checkout == checkout and (checkout / "app.txt").read_text() == "v1"
    assert (checkout / "count").read_text() == "x"


def interrupt(checkout: Path) -> None:
    """Leaves things as `git worktree add` does when it is killed halfway."""
    (Path(git(checkout, "rev-parse", "--absolute-git-dir")) / "locked").write_text("initializing")
    (checkout / "app.txt").unlink()
    checkout.with_name(f"{checkout.name}.ready").unlink()


def test_an_interrupted_checkout_can_be_made_again_and_removed(repo: Path) -> None:
    checkout = old(project(repo)).checkout
    interrupt(checkout)
    old(project(repo))
    assert (checkout / "app.txt").read_text() == "v1"
    interrupt(checkout)
    assert clean(project(repo)) == 1 and not checkout.exists()
    assert "\n" not in git(repo, "worktree", "list")


@pytest.fixture
def submodules(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Adds `lib`, which has a submodule of its own, in v3. The user has not fetched either."""
    settings = tmp_path / "gitconfig"
    settings.write_text('[protocol "file"]\nallow = always\n[user]\nname = T\nemail = t@example.invalid\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    for name in ("deep", "lib"):
        folder = tmp_path / name
        git(tmp_path, "init", "--quiet", str(folder))
        (folder / "code.txt").write_text(name)
        if name == "lib":
            git(folder, "submodule", "--quiet", "add", str(tmp_path / "deep"), "deep")
        git(folder, "add", "--all")
        git(folder, "commit", "--quiet", "-m", name)
    git(repo, "submodule", "--quiet", "add", str(tmp_path / "lib"), "lib")
    git(repo, "commit", "--quiet", "-m", "v3")
    git(repo, "tag", "v3")
    git(repo, "submodule", "--quiet", "deinit", "--force", "--all")
    remove_tree(repo / ".git" / "modules")
    return repo


def test_submodules_are_checked_out_too(submodules: Path) -> None:
    before = users_state(submodules)
    checkout = old(project(submodules), "v3").checkout
    assert (checkout / "lib" / "code.txt").read_text() == "lib"
    assert (checkout / "lib" / "deep" / "code.txt").read_text() == "deep"
    assert users_state(submodules) == before
    shutil.rmtree(checkout / "lib")
    checkout.with_name(f"{checkout.name}.ready").unlink()
    assert (old(project(submodules), "v3").checkout / "lib" / "code.txt").exists()
    assert clean(project(submodules)) == 1 and not checkout.exists()


def test_a_submodule_that_cannot_be_fetched_is_explained(submodules: Path, tmp_path: Path) -> None:
    (tmp_path / "lib").rename(tmp_path / "gone")
    for _ in range(2):
        with pytest.raises(VersionError, match=r"could not get the submodules of `v3`: .*lib"):
            old(project(submodules), "v3")
    (tmp_path / "gone").rename(tmp_path / "lib")
    assert (old(project(submodules), "v3").checkout / "lib" / "code.txt").exists()


def test_two_at_once_share_one_checkout(repo: Path) -> None:
    config = project(repo, setup=COUNT)
    with ThreadPoolExecutor(4) as pool:
        ready = list(pool.map(lambda _: old(config), range(4)))
    assert len({r.checkout for r in ready}) == 1
    assert (ready[0].checkout / "count").read_text() == "x"


def test_waiting_for_another_process_ends(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = old(project(repo)).checkout
    monkeypatch.setattr(worktree, "SETUP_SECONDS", 0.2)
    with locked(checkout, 1), pytest.raises(VersionError, match="another Regressa"):
        old(project(repo))


def test_works_inside_a_git_hook(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_DIR", str(repo / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(repo / ".git" / "index"))
    index = (repo / ".git" / "index").read_bytes()
    assert (old(project(repo / "sub")).cwd / "file.txt").read_text() == "v1"
    assert (repo / ".git" / "index").read_bytes() == index


def test_the_users_git_hooks_do_not_run(repo: Path) -> None:
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho ran > ran.txt\n", newline="\n")
    hook.chmod(0o755)
    assert not (old(project(repo)).checkout / "ran.txt").exists()


def test_a_cache_inside_the_repository_is_refused(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REGRESSA_CACHE", str(repo / "sub" / "cache"))
    with pytest.raises(ConfigError, match="inside your repository"):
        old(project(repo / "sub"))
    assert prepare(project(repo), side="candidate", ref=None, env={}).checkout.samefile(repo)


def test_an_old_version_does_not_see_the_current_ones_files(repo: Path) -> None:
    (repo / "node_modules").mkdir()
    checkout = old(project(repo)).checkout
    assert not any((folder / "node_modules").exists() for folder in (checkout, *checkout.parents[:2]))


def test_clean_removes_only_what_regressa_made(repo: Path, tmp_path: Path) -> None:
    other = Path(shutil.copytree(repo, tmp_path / "other"))
    git(repo, "worktree", "add", "--quiet", "--detach", str(tmp_path / "users"), "v1")
    git(repo, "worktree", "add", "--quiet", "--detach", str(tmp_path / "unplugged"), "v1")
    shutil.rmtree(tmp_path / "unplugged")
    kept = old(project(other)).checkout
    ready = [old(project(repo)), old(project(repo), "v2"), old(project(repo / "sub"))]
    made = [version.checkout for version in ready]
    shutil.rmtree(made[1])
    assert clean(project(repo)) == 3
    assert not any(checkout.exists() for checkout in made) and kept.exists()
    listed = git(repo, "worktree", "list")
    assert listed.count("\n") == 2 and "users" in listed and "unplugged" in listed
    assert (tmp_path / "users" / "app.txt").read_text() == "v1"
    assert clean(project(repo)) == 0
    assert (old(project(repo)).checkout / "app.txt").read_text() == "v1"


def test_clean_does_not_follow_links_out_of_a_checkout(repo: Path, tmp_path: Path) -> None:
    packages = tmp_path / "packages"
    packages.mkdir()
    (packages / "index.js").touch()
    link = f'mklink /J linked "{packages}"' if sys.platform == "win32" else f"ln -s '{packages}' linked"
    checkout = old(project(repo, setup=link)).checkout
    assert (checkout / "linked" / "index.js").exists()
    assert clean(project(repo)) == 1
    assert not checkout.exists() and (packages / "index.js").exists()


def test_clean_leaves_what_another_regressa_is_using(repo: Path) -> None:
    (repo / "regressa.yaml").write_text("app: {run: x}\ncases: cases.yaml\n")
    (repo / "cases.yaml").write_text("{id: one, input: 1, checks: [{contains: x}]}")
    script = (
        "import sys, time; from pathlib import Path\n"
        "from regressa.config.loader import load_project; from regressa.versions.worktree import prepare\n"
        "ready = prepare(load_project(Path(sys.argv[1])), side='base', ref='v1', env={})\n"
        "print(ready.checkout, flush=True); time.sleep(100)\n"
    )
    user = subprocess.Popen([sys.executable, "-c", script, str(repo)], stdout=subprocess.PIPE)
    assert user.stdout
    try:
        checkout = Path(user.stdout.readline().decode().strip())
        assert old(project(repo)).checkout == checkout
        assert clean(project(repo)) == 0 and (checkout / "app.txt").exists()
        (checkout / ".git").unlink()
        with pytest.raises(VersionError, match="another Regressa is using it"):
            old(project(repo))
    finally:
        kill_tree(user)
        user.stdout.close()
    assert clean(project(repo)) == 1 and not checkout.exists()
    assert not list(checkout.parent.glob("*.use"))
