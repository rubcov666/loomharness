"""Use one project scratch root and remove only LoomHarness-owned directories."""

import argparse
from contextlib import contextmanager, suppress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys


DIRECTORY = Path(".loomharness") / "tmp"
MARKER = ".loomharness-scratch"
TOKEN = re.compile(r"(?:[a-f0-9]{20}|[a-f0-9]{32})")


def is_temporary(path):
    parts = tuple(part.casefold() for part in Path(path).parts)
    expected = DIRECTORY.parts
    return any(parts[i:i + len(expected)] == expected for i in range(len(parts)))


def location(project, *, create=False):
    path = Path(project).resolve() / DIRECTORY
    if path.is_symlink() or path.parent.is_symlink() or path.resolve() != path:
        raise ValueError(f"Scratch root must be a real project directory: {path}")
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def checked_token(token):
    if not TOKEN.fullmatch(token):
        raise ValueError("Supply the scratch token or the exact assignment ticket.")
    return token


def check_owner(path, token):
    marker = path / MARKER
    if path.is_symlink() or path.resolve() != path or marker.is_symlink() or not marker.is_file():
        raise ValueError(f"Scratch is not managed by LoomHarness: {path}")
    with marker.open(encoding="ascii") as handle:
        if handle.read(len(token) + 1) != token:
            raise ValueError(f"Scratch token differs: {path}")


def open_scratch(project, token=None):
    token = checked_token(token) if token is not None else secrets.token_hex(16)
    path = location(project, create=True) / token
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        check_owner(path, token)
    else:
        try:
            with (path / MARKER).open("x", encoding="ascii") as marker:
                marker.write(token)
        except OSError:
            try:
                path.rmdir()
            except OSError:
                pass
            raise
    return path


def clean(project, token):
    path = location(project) / checked_token(token)
    if not path.exists() and not path.is_symlink():
        return False
    try:
        check_owner(path, token)
        # Keep the marker until deletion succeeds so a locked file can be retried.
        for child in path.iterdir():
            if child.name == MARKER:
                continue
            with suppress(FileNotFoundError):
                if not child.is_symlink() and child.is_dir():
                    shutil.rmtree(child)
                else:
                    child.unlink()
        marker = path / MARKER
        marker.unlink()
        try:
            path.rmdir()
        except OSError:
            if path.is_dir() and not path.is_symlink():
                with suppress(OSError), marker.open("x", encoding="ascii") as handle:
                    handle.write(token)
            raise
    except (FileNotFoundError, ValueError):
        if path.exists() or path.is_symlink():
            raise
    return True


def environment(path):
    return dict(os.environ, LOOMHARNESS_SCRATCH=str(path), TMPDIR=str(path), TMP=str(path), TEMP=str(path))


@contextmanager
def temporary(project):
    path = open_scratch(project)
    try:
        yield path
    finally:
        try:
            clean(project, path.name)
        except (OSError, ValueError) as error:
            print(f"Scratch cleanup failed for {path.name}: {error}", file=sys.stderr)


def arguments(commands):
    parser = commands.add_parser("scratch", help="use one project folder for disposable files")
    parser.add_argument("--project", type=Path, help="shared project root when working from another directory")
    actions = parser.add_subparsers(dest="scratch_action", required=True)
    actions.add_parser("open", help="allocate or reopen private scratch").add_argument("token", nargs="?")
    actions.add_parser("clean", help="remove owned scratch").add_argument("token")
    run = actions.add_parser("run", help="run a command in scoped scratch and clean it afterwards")
    run.add_argument("command", nargs=argparse.REMAINDER)
    return parser


def command(project, args):
    if args.project is not None:
        project = args.project.resolve(strict=True)
        if not project.is_dir():
            raise ValueError(f"Expected a project directory: {project}")
    if args.scratch_action == "open":
        path = open_scratch(project, args.token)
        print(json.dumps({"path": str(path), "token": path.name}, ensure_ascii=False))
    elif args.scratch_action == "clean":
        print(json.dumps({"removed": clean(project, args.token)}))
    else:
        if args.command[:1] != ["--"] or len(args.command) < 2:
            raise ValueError("Pass a program and its arguments after --.")
        with temporary(project) as path:
            status = subprocess.run(args.command[1:], env=environment(path)).returncode
        return status if status >= 0 else 128 - status
    return 0
