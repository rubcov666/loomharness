"""Exercise a real installation in an isolated user profile on the current OS."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import contextmanager
from unittest.mock import patch


REPO = Path(os.environ.get("LOOMHARNESS_REPO", Path(__file__).resolve().parents[1]))
EVENTS = {"SessionStart", "Stop", "UserPromptSubmit", "PreToolUse"}


def check_release_hashes():
    # Every shipped file at the current commit must be a known previous release,
    # otherwise the next installer run refuses to upgrade (reports a user edit).
    installer = runpy.run_path(str(REPO / "install.py"))
    previous = installer["PREVIOUS_RELEASES"]
    for name in installer["FILES"]:
        data = (REPO / "loomharness" / name).read_bytes().replace(b"\r\n", b"\n")
        digest = hashlib.sha256(data).hexdigest()
        assert digest in previous.get(name, ()), f"add the current hash of {name} to PREVIOUS_RELEASES"


@contextmanager
def temporary_profile():
    fixture = tempfile.TemporaryDirectory()
    try:
        yield Path(fixture.name).resolve()
    finally:
        # On Windows a Codex helper can briefly retain its working directory.
        deadline = time.monotonic() + 10
        while True:
            try:
                fixture.cleanup()
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) != 32 or time.monotonic() >= deadline:
                    raise
                time.sleep(0.2)


def exercise(base, custom_home, check_registry):
    home = base / ("Profile Ω O'Brien $test" if custom_home else "home")
    project = base / "project-Ω"
    project.mkdir(parents=True)
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), TMPDIR=str(base),
               TMP=str(base), TEMP=str(base), PYTHONIOENCODING="utf-8")
    codex_home = home / ".codex"
    env.pop("CODEX_HOME", None)
    if custom_home:
        codex_home = base / "custom codex"
        env["CODEX_HOME"] = str(codex_home)
    config = codex_home / "hooks.json"
    foreign = {"hooks": [{"type": "command", "command": "echo existing"}]}
    if custom_home:
        config.parent.mkdir()
        config.write_text(json.dumps({"hooks": {"SessionStart": [foreign]}}), encoding="utf8")

    install = [sys.executable, "-I", "-X", "utf8", str(REPO / "install.py")]
    subprocess.run(install, env=env, cwd=project, check=True, capture_output=True)
    first = config.read_bytes()
    subprocess.run(install, env=env, cwd=project, check=True, capture_output=True)
    assert config.read_bytes() == first
    groups = json.loads(first)["hooks"]
    assert set(groups) == EVENTS
    assert sum(map(len, groups.values())) == 4 + int(custom_home)
    if custom_home:
        assert groups["SessionStart"][0] == foreign
    dest = home / ".agents/skills/loomharness"
    for relative in ("SKILL.md", "agents/openai.yaml", "scripts/harness.py", "references/helper.md",
                     "scripts/context.py", "scripts/ssh_windows.py", "scripts/view.py", "references/context.md",
                     "scripts/plan.py", "scripts/javac_cache.py", "references/verification.md",
                     "scripts/team.py", "scripts/team_usage.py", "scripts/team_flow.py", "scripts/model_policy.py", "references/team.md",
                     "scripts/initiative.py", "scripts/inbox.py", "scripts/metrics.py", "scripts/records.py",
                     "scripts/review_queue.py", "scripts/team_models.py", "scripts/record_wait.js",
                     "references/adaptive-team.md",
                     "references/organization.md", "references/initiative.md",
                     "references/review.md", "references/delivery.md", "references/executor.md",
                     "references/telemetry.md", "references/commands.md"):
        assert (dest / relative).read_bytes() == (REPO / "loomharness" / relative).read_bytes()

    def doctor(session, *args):
        command = [sys.executable, "-I", "-X", "utf8", str(dest / "scripts/harness.py"), "doctor", *args]
        result = subprocess.run(command, env=dict(env, CODEX_THREAD_ID=session), cwd=project,
                                capture_output=True, check=True, timeout=25)
        return json.loads(result.stdout)

    offline = ("--codex", str(base / "absent-codex"))
    before = doctor("fixture", *offline)
    assert before["projectEnabled"] is None and before["lastHook"] is None
    assert before["codexRegistry"]["status"] == "unavailable" and before["session"] == "fixture"
    assert before["userHookFile"]["status"] == "read" and set(before["userHookFile"]["events"]) == EVENTS
    assert not (codex_home / "loomharness/projects.sqlite3").exists()

    def invoke(name, **fields):
        command = groups[name][-1]["hooks"][0]["command"]
        event = {"hook_event_name": name, "cwd": str(project), "session_id": "fixture", **fields}
        result = subprocess.run(command, shell=True, input=json.dumps(event).encode(), cwd=project,
                                env=env, capture_output=True, timeout=12, check=True)
        return json.loads(result.stdout) if result.stdout.strip() else None

    subprocess.run(["git", "init", "-q", "-b", "install-test"], cwd=project, env=env, check=True)
    question = "Enable LoomHarness hooks for this project?"
    assert question in invoke("SessionStart")["hookSpecificOutput"]["additionalContext"]
    assert invoke("Stop", last_assistant_message=question) is None
    assert "Project hooks enabled." in invoke("UserPromptSubmit", prompt="Да")["hookSpecificOutput"]["additionalContext"]
    (project / "PLAN.md").write_text("Next step: check the import.", encoding="utf8")
    assert "1 | Next step" in invoke("UserPromptSubmit", prompt="What's next?")["hookSpecificOutput"]["additionalContext"]
    # Run the exact command the enabled hook gives the agent, even in a path
    # with spaces, apostrophes and a dollar sign, without resolving Python on PATH.
    message = invoke("UserPromptSubmit", prompt="Continue", session_id="view-smoke")["hookSpecificOutput"]["additionalContext"]
    prefix = message.splitlines()[-1]
    (project / "sample.json").write_bytes(b'[{"id":7}]')
    shell = [shutil.which("powershell"), "-NoProfile", "-Command"] if os.name == "nt" else ["/bin/sh", "-c"]
    result = subprocess.run([*shell, prefix + " sample.json"], cwd=project, env=env, capture_output=True, check=True)
    assert json.loads(result.stdout) == [{"id": 7}]
    check = invoke("PreToolUse", tool_name="apply_patch", tool_input={"command": "*** Add File: STATE.json"})
    assert check["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "install-test" in invoke("Stop")["systemMessage"]
    report = doctor("fixture", *(() if check_registry else offline))
    assert report["projectEnabled"] is True and Path(report["project"]) == project
    assert report["lastHook"]["event"] == "Stop" and report["lastHook"]["client"] == "codex"
    assert doctor("unseen-chat", *offline)["lastHook"] is None
    if check_registry:
        registry = report["codexRegistry"]
        assert registry["status"] == "queried" and not registry["errors"], report
        hooks = registry["hooks"]
        assert len(hooks) == 4 and all(h["enabled"] and h["source"] == "user" for h in hooks), hooks
        assert all(h["trustStatus"] in ("managed", "trusted", "untrusted", "modified") for h in hooks)
        assert {h["eventName"].casefold() for h in hooks} == {e.casefold() for e in EVENTS}

    skill = dest / "SKILL.md"
    skill.write_text("local edits", encoding="utf8")
    assert subprocess.run(install, env=env, cwd=project, capture_output=True).returncode != 0
    assert skill.read_text(encoding="utf8") == "local edits" and config.read_bytes() == first


def check_homebrew_interpreter(base):
    installer = runpy.run_path(str(REPO / "install.py"))
    python_name = f"python{sys.version_info.major}.{sys.version_info.minor}"
    formula = python_name.replace("python", "python@", 1)
    old_binary = base / "Cellar" / formula / "old" / "bin" / python_name
    stable = base / "opt" / formula / "bin" / python_name
    for executable in (old_binary, stable):
        executable.parent.mkdir(parents=True)
        executable.touch()
    with patch.object(sys, "executable", str(old_binary)), patch.object(sys, "prefix", sys.base_prefix):
        assert installer["hook_python"]() == stable.as_posix()


def check_reinstall_activation(base, check_registry):
    home, project = base / "home $activation", base / "existing project"
    project.mkdir(parents=True)
    codex_home = home / ".codex"
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), CODEX_HOME=str(codex_home),
               PYTHONIOENCODING="utf8")
    python = [sys.executable, "-I", "-X", "utf8"]
    installer = [*python, str(REPO / "install.py"), "--cli", "codex", "--project", str(project)]
    helper = home / ".agents/skills/loomharness/scripts/harness.py"

    def run(argv, cwd=project):
        result = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, encoding="utf8", timeout=30)
        assert result.returncode == 0, (argv, result.stdout, result.stderr)
        return result.stdout

    def setup(*args):
        return json.loads(run([*python, str(helper), "setup", *args]))

    def install():
        return json.loads(run(installer, cwd=REPO).splitlines()[-1])

    first = install()
    assert Path(first["project"]) == project and Path(first["cwd"]) == project
    assert first["projectEnabled"] is None and first["question"]["options"] == ["Enable LoomHarness", "Keep LoomHarness off"]
    assert not (codex_home / "loomharness/projects.sqlite3").exists()
    run(first["declineArgv"])

    config = codex_home / "config.toml"
    if check_registry:
        hook_file = codex_home / "hooks.json"
        registrations = json.loads(hook_file.read_text(encoding="utf8"))
        registrations["hooks"]["SessionStart"].append({"hooks": [{
            "type": "command", "command": "echo unrelated", "statusMessage": "LoomHarness · unrelated fixture",
        }]})
        hook_file.write_text(json.dumps(registrations), encoding="utf8")
        request = runpy.run_path(str(REPO / "loomharness/scripts/context.py"))["codex_request"]
        with patch.dict(os.environ, env, clear=True):
            hooks = request(project, "hooks/list", {"cwds": [str(project)]})["data"][0]["hooks"]
        unrelated = next(h for h in hooks if h["command"] == "echo unrelated")
        start = next(h for h in hooks if h["eventName"] == "sessionStart" and h != unrelated)
        stop = next(h for h in hooks if h["eventName"] == "stop")

        def hook_settings(disabled, awaiting_trust):
            rows = []
            for hook in hooks:
                key = json.dumps(hook["key"], ensure_ascii=False)
                rows.append(f'[hooks.state.{key}]\nenabled = {str(hook not in disabled).lower()}')
                if hook not in awaiting_trust:
                    rows.append(f'trusted_hash = {json.dumps(hook["currentHash"])}')
            return "\n".join(rows) + "\n"

        disabled_settings = hook_settings([start, stop, unrelated], [stop])
        config.write_text(disabled_settings, encoding="utf8")

    helper.unlink()
    repaired = install()
    assert helper.is_file() and repaired["projectEnabled"] is False and repaired["question"] is not None
    assert repaired["declineArgv"] is None
    if check_registry:
        assert repaired["hookActivation"]["disabledEvents"] == ["SessionStart", "Stop"], repaired
        assert config.read_text(encoding="utf8") == disabled_settings

    applied = json.loads(run(repaired["enableArgv"]))
    assert applied["projectEnabled"] is True and applied["question"] is None
    assert Path(applied["skillPath"]).is_file()
    if check_registry:
        result = applied["hookActivation"]
        assert result["disabledEvents"] == [] and result["reviewEvents"] == ["Stop"], applied
        assert result["trustReview"]["handlers"] == [stop["statusMessage"]]
        assert "Settings → Hooks" in result["trustReview"]["desktop"] and "/hooks" in result["trustReview"]["terminal"]
        before = tomllib.loads(disabled_settings)["hooks"]["state"]
        after = tomllib.loads(config.read_text(encoding="utf8"))["hooks"]["state"]
        assert after == {key: dict(state, enabled=True) if key in (start["key"], stop["key"]) else state
                         for key, state in before.items()}
        config.write_text(hook_settings([unrelated], []), encoding="utf8")
        ready = setup()
        assert ready["hookActivation"]["state"] == "ready" and ready["question"] is None
        feature_disabled = "[features]\nhooks = false\n"
        config.write_text(feature_disabled, encoding="utf8")
        stopped = setup()
        assert stopped["hookActivation"]["state"] == "action_required" and stopped["question"] is not None
        assert "hooks = false" in stopped["hookActivation"]["nextStep"], stopped
        assert json.loads(run(stopped["enableArgv"]))["hookActivation"]["state"] == "action_required"
        assert config.read_text(encoding="utf8") == feature_disabled

    unavailable = setup("--codex", str(base / "absent-codex"))
    assert unavailable["projectEnabled"] is True and unavailable["question"] is not None
    assert unavailable["hookActivation"]["state"] == "unverified"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--codex", action="store_true", help="Also verify registration with the Codex CLI")
    args = parser.parse_args()
    check_release_hashes()
    with temporary_profile() as base:
        check_homebrew_interpreter(base / "homebrew")
        exercise(base / "default", False, False)
        exercise(base / "custom", True, args.codex)
        check_reinstall_activation(base / "activation", args.codex)
    print("PASS: install, local edits, four hooks and separate project and client activation after reinstall")
