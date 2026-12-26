"""The tar files that go into a container and come back out."""

from __future__ import annotations

import os
import tarfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import IO

ROOT = PurePosixPath("/regressa")
UID = 1000
_CHUNK = 1 << 20

_TEMPLATES = (".example", ".sample", ".template")


def pack(target: Path, sources: Mapping[str, Path], *, leave_out: bool = True) -> None:
    """Folders to put under ROOT, owned by the container's user, plus an empty `trial` folder.
    Leaves out git's data, stored runs, and `.env` files: those hold keys, and what runs in
    the container is not trusted with any that `app.env` does not list."""
    git = {f"{ROOT.name}/{name}/.git" for name in sources}

    def wanted(info: tarfile.TarInfo) -> tarfile.TarInfo | None:
        name = PurePosixPath(info.name).name
        skip = leave_out and (info.name in git or name == ".regressa" or _holds_keys(name))
        return None if skip else _owned(info)

    with tarfile.open(target, "w") as archive:
        for folder in (ROOT.name, f"{ROOT.name}/trial"):
            info = tarfile.TarInfo(folder)
            info.type = tarfile.DIRTYPE
            archive.addfile(_owned(info))
        for name, source in sources.items():
            archive.add(source, f"{ROOT.name}/{name}", filter=wanted)


def _holds_keys(name: str) -> bool:
    return name == ".env" or (name.startswith(".env.") and not name.endswith(_TEMPLATES))


def _owned(info: tarfile.TarInfo) -> tarfile.TarInfo:
    # Windows does not know which files are programs, so there all of them are.
    access = 0o755 if os.name == "nt" or info.isdir() else 0o600
    return info.replace(uid=UID, gid=UID, uname="", gname="", mode=info.mode | access, deep=False)


def unpack(archive: Path, target: Path, *, limit: int) -> None:
    """What is inside the archive's one top folder. The container is not trusted: symbolic
    links are left out, and a path that leads outside `target` or more than `limit` bytes on
    disk is a ValueError."""
    root = target.resolve()
    written: dict[str, Path] = {}
    left_out: set[str] = set()
    size = 0
    with tarfile.open(archive) as source:
        for member in source:
            path = _place(member, root)
            if member.isdir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            content = _open(source, member, written, left_out)
            if content is None:
                left_out.add(member.name)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            size = _write(content, path, size, limit)
            written[member.name] = path
            if member.mode & 0o100:
                path.chmod(0o755)


def _place(member: tarfile.TarInfo, root: Path) -> Path:
    parts = PurePosixPath(member.name).parts
    path = Path(os.path.normpath(root.joinpath(*parts[1:])))
    # Also checked as a path of this system: `\\` and `C:` mean something on Windows only.
    if ".." in parts or not path.is_relative_to(root) or (path == root and not member.isdir()):
        raise ValueError(f"{member.name} is outside the folder")
    return path


def _open(
    source: tarfile.TarFile, member: tarfile.TarInfo, written: Mapping[str, Path], left_out: set[str]
) -> IO[bytes] | None:
    """None for what is left out. A hard link becomes a copy of the file it names."""
    if member.isreg():
        return source.extractfile(member)
    if not member.islnk() or member.linkname in left_out:
        return None
    if member.linkname not in written:
        raise ValueError(f"{member.name} links to {member.linkname}, which is not there")
    return written[member.linkname].open("rb")


def _write(content: IO[bytes], path: Path, size: int, limit: int) -> int:
    """The new total. Counts what is written, because links and holes make a small archive large."""
    with content, path.open("wb") as file:
        while chunk := content.read(_CHUNK):
            size += len(chunk)
            if size > limit:
                raise ValueError(f"the files take more than {limit} bytes")
            file.write(chunk)
    return size
