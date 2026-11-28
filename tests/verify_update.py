"""Self-update checks: config, throttled check, git-path apply guards, overlay, rollback.

The suite runs against the real self_update.py interface (branch/head based):
load_config/save_config, check(), apply_update(), rollback(), overlay().
"""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time as time_module
from unittest.mock import patch


SCRIPTS = Path(os.environ.get("LOOMHARNESS_REPO", Path(__file__).resolve().parents[1])) / "loomharness/scripts"


def load():
    spec = importlib.util.spec_from_file_location("harness_self_update_under_test", SCRIPTS / "self_update.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_config_roundtrip(home):
    with patch.dict(os.environ, CODEX_HOME=str(home)):
        updater = load()
        updater.save_config({"origin": "git-url", "branch": "main", "last_check": 1.0})
        cfg = updater.load_config()
        assert cfg["origin"] == "git-url" and cfg["branch"] == "main"
        # A torn write must never be read back as a valid partial config.
        assert json.loads(updater.config_path().read_text(encoding="utf8"))["origin"] == "git-url"


def test_check_throttles_remote_lookup(home, target):
    with patch.dict(os.environ, CODEX_HOME=str(target)):
        updater = load()
        updater.save_config({"origin": "git-url", "branch": "main"})
        calls = []
        with patch.object(updater, "skill_root", lambda: target), \
             patch.object(updater, "remote_head",
                          lambda origin, branch: calls.append((origin, branch)) or "sha"):
            cfg = updater.check(force=True)
            assert cfg["remote_head"] == "sha" and len(calls) == 1
            again = updater.check()
            assert again["remote_head"] == "sha" and len(calls) == 1  # within 24h: no network


def test_check_uses_public_default_source(target):
    with patch.dict(os.environ, CODEX_HOME=str(target)):
        updater = load()
        with patch.object(updater, "skill_root", lambda: target), \
             patch.object(updater, "remote_head", return_value="sha") as remote:
            cfg = updater.check(force=True)
        assert cfg["origin"] == "https://github.com/rubcov666/loomharness.git"
        remote.assert_called_once_with(cfg["origin"], "main")


def make_git_skill(target):
    (target / ".git").mkdir(parents=True)
    (target / "SKILL.md").write_text("# LoomHarness\n", encoding="utf8")
    (target / "VERSION").write_text("1.0.0\n", encoding="utf8")
    (target / "scripts").mkdir()
    (target / "scripts" / "harness.py").write_text("print('ok')\n", encoding="utf8")
    return target


def test_apply_rejects_modified_tracked_files(home, target):
    make_git_skill(target)
    with patch.dict(os.environ, CODEX_HOME=str(home)):
        updater = load()
        calls = []

        def fake_run_git(args, timeout=60):
            calls.append(args)
            if args[-1] == "--porcelain":
                return " M scripts/harness.py\n"
            return "git-url"
        with patch.object(updater, "skill_root", lambda: target), \
             patch.object(updater, "remote_head", lambda origin, branch: "remote-sha"), \
             patch.object(updater, "run_git", fake_run_git):
            try:
                updater.apply_update()
            except ValueError as exc:
                assert "uncommitted changes" in str(exc)
            else:
                raise AssertionError("expected ValueError for modified tracked files")
        assert not any("fetch" in c for c in calls), "fetch must not run on a dirty tree"


def mock_git_update(args, states, status=""):
    if args[-1] == "--porcelain":
        return status
    if "ls-tree" in args:
        return "\n".join(args[args.index("--") + 1:])
    if args[-1] == "HEAD":
        return next(states)
    if args[-1] == "FETCH_HEAD":
        return "after"
    return "git-url"


def test_apply_allows_untracked_files(home, target):
    make_git_skill(target)
    (target / "MY-NOTES.txt").write_text("user data\n", encoding="utf8")
    with patch.dict(os.environ, CODEX_HOME=str(home)):
        updater = load()
        states = iter(("before", "after"))

        def fake_run_git(args, timeout=60):
            return mock_git_update(args, states, "?? MY-NOTES.txt\n")
        with patch.object(updater, "skill_root", lambda: target), \
             patch.object(updater, "remote_head", lambda origin, branch: "remote-sha"), \
             patch.object(updater, "run_git", fake_run_git):
            message = updater.apply_update()
        assert "Updated" in message


def test_apply_rolls_back_on_broken_compile(home, target):
    import py_compile
    make_git_skill(target)
    with patch.dict(os.environ, CODEX_HOME=str(home)):
        updater = load()
        states = iter(("before", "after"))
        calls = []

        def fake_run_git(args, timeout=60):
            calls.append(args)
            return mock_git_update(args, states)

        def broken(root):
            raise py_compile.PyCompileError(SyntaxError, SyntaxError("broken"), "tool.py")
        with patch.object(updater, "skill_root", lambda: target), \
             patch.object(updater, "remote_head", lambda origin, branch: "remote-sha"), \
             patch.object(updater, "run_git", fake_run_git), \
             patch.object(updater, "compile_check", broken):
            try:
                updater.apply_update()
            except ValueError as exc:
                assert "does not compile" in str(exc)
            else:
                raise AssertionError("expected ValueError on broken compile")
        reset = [c for c in calls if "reset" in c and "--hard" in c]
        assert reset and reset[0][-1] == "before", "rollback must restore the pre-pull HEAD"


def test_apply_success_updates_head(home, target):
    make_git_skill(target)
    with patch.dict(os.environ, CODEX_HOME=str(home)):
        updater = load()
        states = iter(("before", "after"))

        def fake_run_git(args, timeout=60):
            return mock_git_update(args, states)
        with patch.object(updater, "skill_root", lambda: target), \
             patch.object(updater, "remote_head", lambda origin, branch: "remote-sha"), \
             patch.object(updater, "run_git", fake_run_git):
            message = updater.apply_update()
        assert "Updated" in message
        cfg = updater.load_config()
        assert cfg["local_head"] == "after" and cfg["before_head"] == "before"


def test_overlay_keeps_untracked_top_level_files(target):
    updater = load()
    source = target.with_name("overlay-source")
    (source / "scripts").mkdir(parents=True)
    (source / "scripts" / "new.py").write_text("print('new')\n", encoding="utf8")
    (target / "scripts").mkdir(parents=True)
    (target / "scripts" / "old.py").write_text("print('old')\n", encoding="utf8")
    (target / "MY-NOTES.txt").write_text("user data\n", encoding="utf8")
    updater.overlay(source, target)
    assert (target / "scripts" / "new.py").is_file(), "new tracked file must appear"
    assert not (target / "scripts" / "old.py").exists(), "stale tracked file must go"
    assert (target / "MY-NOTES.txt").read_text(encoding="utf8") == "user data\n", "user file must survive"


def test_rollback_git_path(home, target):
    make_git_skill(target)
    with patch.dict(os.environ, CODEX_HOME=str(home)):
        updater = load()
        updater.save_config({"before_head": "abc123"})
        with patch.object(updater, "skill_root", lambda: target), \
             patch.object(updater, "run_git", lambda args, timeout=60: ""):
            message = updater.rollback()
        assert "abc123" in message


def test_packaged_update_and_missing_script_repair(base):
    home = base / "home"
    home.mkdir(parents=True)
    codex_home = home / ".codex"
    project = base / "project"
    project.mkdir()
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), CODEX_HOME=str(codex_home))
    repo = SCRIPTS.parents[1]

    def run(script, *args, ok=True):
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", str(script), *args], cwd=project,
                                env=env, capture_output=True, encoding="utf8", timeout=30)
        assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
        return result.stdout if ok else result.stderr

    def git(path, *args):
        return subprocess.check_output(["git", "-C", str(path), *args], encoding="utf8", timeout=20)

    installer = repo / "install.py"
    run(installer, "--cli", "codex")
    dest = home / ".agents/skills/loomharness"
    entry = dest / "scripts/harness.py"
    installed_version = (dest / "VERSION").read_bytes()
    data = codex_home / "loomharness"
    data.mkdir()
    board_note = data / "project-note.txt"
    board_note.write_text("existing project data", encoding="utf8")
    foreign = {"type": "command", "command": "echo external hook", "statusMessage": "Project hook"}
    hooks_file = codex_home / "hooks.json"
    settings = json.loads(hooks_file.read_text(encoding="utf8"))
    start = settings["hooks"]["SessionStart"][0]["hooks"]
    start.append(foreign)

    source = base / "checkout"
    shutil.copytree(SCRIPTS.parent, source / "loomharness", ignore=shutil.ignore_patterns("__pycache__"))
    (source / "loomharness/VERSION").write_text("9.8.7\n", encoding="utf8")
    (source / "README.md").write_text("Repository landing page", encoding="utf8")
    git(source, "init", "-q", "-b", "main")
    git(source, "add", "--all")
    git(source, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
    run(entry, "update", "--set-origin", str(source))
    assert "version 9.8.7" in run(entry, "update", "--apply")
    assert (dest / "VERSION").read_text(encoding="utf8").strip() == "9.8.7"
    assert not (dest / ".git").exists() and not (dest / "loomharness").exists()
    assert "--help" in run(entry, "--help")
    run(entry, "update", "--rollback")
    assert (dest / "VERSION").read_bytes() == installed_version
    assert "New version available" in run(entry, "update")

    # Simulate the old updater's partial installation and its stale hook command.
    shutil.copytree(source, dest, dirs_exist_ok=True)
    entry.unlink()
    for groups in settings["hooks"].values():
        groups[0]["hooks"][0]["command"] = f"'/opt/homebrew/Cellar/python@3.11/old/bin/python3.11' -I -X utf8 '{entry.as_posix()}' hook"
    hooks_file.write_text(json.dumps(settings), encoding="utf8")
    run(installer, "--cli", "codex")
    assert entry.is_file()
    repaired = json.loads(hooks_file.read_text(encoding="utf8"))["hooks"]
    assert len(repaired) == 4 and all(len(groups) == 1 for groups in repaired.values())
    assert repaired["SessionStart"][0]["hooks"][1] == foreign
    for groups in repaired.values():
        command = groups[0]["hooks"][0]["command"]
        assert entry.as_posix() in command and "/Cellar/" not in command
    event = json.dumps({"hook_event_name": "SessionStart", "cwd": str(project), "session_id": "recovered"})
    hook = subprocess.run(repaired["SessionStart"][0]["hooks"][0]["command"], cwd=project, env=env,
                          shell=True, input=event, capture_output=True, encoding="utf8", timeout=15)
    assert hook.returncode == 0 and "Enable LoomHarness hooks" in hook.stdout, hook.stderr
    assert board_note.read_text(encoding="utf8") == "existing project data"
    assert "version 9.8.7" in run(entry, "update", "--apply")
    assert entry.is_file() and "--help" in run(entry, "--help")

    git(source, "rm", "loomharness/scripts/harness.py")
    git(source, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "incomplete package")
    assert "missing scripts/harness.py" in run(entry, "update", "--apply", ok=False)
    assert entry.is_file() and (dest / "VERSION").read_text(encoding="utf8").strip() == "9.8.7"


if __name__ == "__main__":
    base = Path(tempfile.mkdtemp())
    try:
        test_config_roundtrip(base / "codex-cfg")
        test_check_throttles_remote_lookup(base / "codex-throttle", base / "skill-throttle")
        test_check_uses_public_default_source(base / "codex-noorigin")
        test_apply_rejects_modified_tracked_files(base / "codex-dirty", base / "skill-dirty")
        test_apply_allows_untracked_files(base / "codex-untracked", base / "skill-untracked")
        test_apply_rolls_back_on_broken_compile(base / "codex-compile", base / "skill-compile")
        test_apply_success_updates_head(base / "codex-ok", base / "skill-ok")
        test_overlay_keeps_untracked_top_level_files(base / "skill-overlay")
        test_rollback_git_path(base / "codex-rb", base / "skill-rb")
        test_packaged_update_and_missing_script_repair(base / "packaged")
    finally:
        deadline = time_module.monotonic() + 10
        while True:
            try:
                shutil.rmtree(base)
                break
            except PermissionError:
                if time_module.monotonic() >= deadline:
                    raise
                time_module.sleep(0.2)
    print("PASS: update cache, Git guards, packaged update and rollback, missing-script repair and stale hook refresh")
