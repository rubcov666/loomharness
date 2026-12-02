from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


script = Path(sys.argv[1]).resolve()

with tempfile.TemporaryDirectory() as fixture:
    root = Path(fixture) / "Working directory Ω"
    root.mkdir()
    temp = Path(fixture) / "temp"
    temp.mkdir()
    env = dict(os.environ, TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
               CODEX_HOME=str(temp/"profile"), CODEX_THREAD_ID="test-thread")

    def run(*args, raw=None, ok=True):
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", str(script), *args],
                                input=raw, encoding="utf8", capture_output=True, env=env, cwd=root)
        assert (result.returncode == 0) == ok, result
        return result.stdout

    def event(name, session="test-thread", tool="apply_patch", target="STATE.json", cwd=None, **fields):
        data = {"cwd": str(cwd or root), "hook_event_name": name, "session_id": session,
                "tool_name": tool, "tool_input": {"command": f"*** Begin Patch\n*** Update File: {target}\n*** End Patch"}, **fields}
        return json.loads(run("hook", raw=json.dumps(data)) or "null")

    def denied(**params):
        return event("PreToolUse", **params)["hookSpecificOutput"]["permissionDecision"] == "deny"

    question = "Включить хуки LoomHarness для этого проекта?"
    def note(result):
        return result["hookSpecificOutput"]["additionalContext"]
    english = Path(fixture) / "English project"
    english.mkdir()
    en_question = "Enable LoomHarness hooks for this project?"
    initial = note(event("SessionStart", cwd=english))
    assert en_question in initial and question not in initial and "LoomHarness on" in initial
    assert "request_user_input_async" in initial and "two translated choices" in initial
    assert "setup --cli codex --activate" in initial and "only when selectable input is unavailable" in initial
    for client, tool in (("claude", "AskUserQuestion"), ("gemini", "ask_user"),
                         ("opencode", "question"), ("antigravity", None), ("portable", None)):
        payload = {"cwd": str(english), "hook_event_name": "SessionStart", "session_id": client}
        hint = note(json.loads(run("hook", "--cli", client, raw=json.dumps(payload))))
        assert "host's selectable input tool" in hint and "only when selectable input is unavailable" in hint
        assert "request_user_input" not in hint
        if tool:
            assert f"prefer {tool} if exposed" in hint
        activation = "harness.py enable" if client == "portable" else f"setup --cli {client} --activate"
        assert activation in hint
    payload = {"cwd": str(english), "hook_event_name": "UserPromptSubmit",
               "session_id": "opencode-first-prompt", "prompt": "Please check this project."}
    first = run("hook", "--cli", "opencode", raw=json.dumps(payload))
    assert "prefer question if exposed" in note(json.loads(first))
    assert run("hook", "--cli", "opencode", raw=json.dumps(payload)) == ""
    # A bare answer belongs only to the preceding question in this session and project.
    event("Stop", last_assistant_message="A quote: " + en_question, cwd=english)
    assert event("UserPromptSubmit", prompt="Yes", cwd=english) is None
    event("Stop", last_assistant_message=en_question, cwd=english)
    assert event("UserPromptSubmit", session="different", prompt="Yes", cwd=english) is None
    assert event("UserPromptSubmit", prompt="yes") is None
    event("Stop", last_assistant_message=en_question, cwd=english)
    assert "Project hooks enabled." in note(event("UserPromptSubmit", prompt="Yes!", cwd=english))
    assert event("UserPromptSubmit", prompt='"LoomHarness off"', cwd=english) is None
    assert "Project hooks disabled." in note(event("UserPromptSubmit", prompt="LoomHarness off", cwd=english))
    assert event("SessionStart", cwd=english) is None
    assert "Project hooks enabled." in note(event("UserPromptSubmit", prompt="LoomHarness on", cwd=english))
    assert en_question in note(event("SessionStart"))
    assert event("UserPromptSubmit", prompt="да") is None
    other = Path(fixture)/"Other project"
    other.mkdir()
    event("Stop", last_assistant_message=question, cwd=other)
    assert event("UserPromptSubmit", prompt="нет", session="other-thread", cwd=other) is None
    assert "Project hooks disabled." in note(event("UserPromptSubmit", prompt="Нет.", cwd=other))
    assert event("SessionStart", session="new-thread", cwd=other) is None
    assert event("PreToolUse", cwd=other) is None
    assert not list(other.iterdir())
    assert event("UserPromptSubmit", prompt="да", cwd=other) is None
    assert "Project hooks enabled." in note(event("UserPromptSubmit", prompt="Включи хуки LoomHarness", cwd=other))
    assert "loomharness" in note(event("SessionStart", cwd=other, session="other-chat"))
    assert "Project hooks disabled." in note(event("UserPromptSubmit", prompt="Отключи хуки LoomHarness", cwd=other))
    nested = other/"nested"
    nested.mkdir()
    assert en_question in note(event("SessionStart", cwd=nested))
    (other/".git").mkdir()
    assert event("SessionStart", cwd=nested) is None
    (nested/".git").mkdir()
    assert en_question in note(event("SessionStart", cwd=nested))
    # A quoted conversation or a yes from a different project cannot grant consent.
    event("Stop", last_assistant_message="Example: "+question)
    assert event("UserPromptSubmit", prompt="да") is None
    event("Stop", last_assistant_message=question)
    assert event("UserPromptSubmit", prompt="да", cwd=nested) is None
    assert event("UserPromptSubmit", prompt="да") is None
    assert en_question in note(event("SessionStart", source="compact"))
    event("Stop", last_assistant_message=question)
    event("Stop", session="overlapping", last_assistant_message=question)
    first_enabled = note(event("UserPromptSubmit",prompt="Да!"))
    by_request = "only on an explicit request in this task"
    assert "Project hooks enabled." in first_enabled and by_request in first_enabled and "scripts/view.py" in first_enabled
    assert "rg -n -C 2" in first_enabled and "30 seconds" in first_enabled
    assert "references/team.md" in first_enabled
    assert "init --goal GOAL --cards -" in first_enabled
    assert "then start or reuse its exact role" in first_enabled
    assert "check current evidence and challenge assumptions" in first_enabled
    assert "wait for the user's explicit choice before dependent edits" in first_enabled
    assert "apply clear instructions directly." in first_enabled
    assert "context.py promotion-check" in first_enabled
    assert "confirm each deferred change is absent or unchanged" in first_enabled
    assert not (Path(env["CODEX_HOME"]) / "loomharness" / "teams").exists()
    # A repeat SessionStart of the same chat injects nothing (receipt dedup).
    assert event("SessionStart") is None
    assert event("UserPromptSubmit", prompt="Continue the investigation") is None
    old_chat = {"session": "already-open", "prompt": "Check all logs", "message_id": "already-open-request"}
    old_key = json.dumps(["project", False, "1.5.0", "already-open", os.path.normcase(str(root.resolve()))])
    with closing(sqlite3.connect(Path(env["CODEX_HOME"]) / "loomharness/projects.sqlite3")) as db, db:
        db.execute("INSERT INTO delegation_notices VALUES (?)", (hashlib.sha256(old_key.encode()).digest(),))
    new_hint = note(event("UserPromptSubmit", **old_chat))
    assert by_request in new_hint and "rg -n -C 2" in new_hint and "30 seconds" in new_hint
    version = (script.parents[1] / "VERSION").read_text(encoding="utf-8").strip()
    assert f"LoomHarness {version} workflow." in new_hint
    assert "references/team.md" in new_hint
    assert event("UserPromptSubmit", **old_chat) is None
    doctor = json.loads(run("doctor", "--recorded-only"))
    assert doctor["runtimeVersion"] == version and not doctor["teamBoard"]
    assert doctor["lastHook"]["workflowVersion"] == version
    assert doctor["codexRegistry"]["status"] == "not_queried"
    live_edit = {"session": "live-edit", "target": "docs/guide.md"}
    withheld = event("PreToolUse", **live_edit)["hookSpecificOutput"]
    assert withheld["permissionDecision"] == "deny"
    live_hint = withheld["permissionDecisionReason"]
    assert f"LoomHarness {version} workflow." in live_hint
    assert "unspecified baseline or time window for a target" in live_hint
    assert "wait for the user's explicit choice before dependent edits" in live_hint
    assert event("PreToolUse", **live_edit) is None
    assert event("UserPromptSubmit", session="live-edit", prompt="Continue") is None

    with closing(sqlite3.connect(root / ".loomharness/data/workflow.sqlite3")) as db, db:
        db.executemany("INSERT INTO workflow_deliveries VALUES(?,?,?,?,?)",
                       [(chat, "1.5.1", "SessionStart", 0, None)
                        for chat in ("old-shell", "old-stop", "old-team", "old-gemini")])
    shell_hint = note(event("PreToolUse", session="old-shell", tool="Bash"))
    assert shell_hint.startswith(f"LoomHarness {version} workflow.") and len(shell_hint) < 1500
    assert event("PreToolUse", session="old-shell", tool="Bash") is None
    assert event("UserPromptSubmit", session="old-shell", prompt="Continue") is None
    stopped = event("Stop", session="old-stop")
    assert stopped["decision"] == "block" and stopped["reason"].startswith(f"LoomHarness {version} workflow.")
    assert event("Stop", session="old-stop", stop_hook_active=True) is None
    assert event("Stop", session="old-stop") is None
    gemini_stop = dict(cwd=str(root), hook_event_name="AfterAgent", session_id="old-gemini")
    assert json.loads(run("hook", "--cli", "gemini", raw=json.dumps(gemini_stop)))["decision"] == "deny"
    assert run("hook", "--cli", "gemini", raw=json.dumps(gemini_stop)) == ""

    intake_cmd = [sys.executable, "-I", "-B", str(script.with_name("team.py")), "--actor", "old-team", "intake"]
    first_intake = json.loads(subprocess.check_output(intake_cmd, env=env, cwd=root))
    assert first_intake["workflow"].startswith(f"LoomHarness {version} workflow.")
    assert "workflow" not in json.loads(subprocess.check_output(intake_cmd, env=env, cwd=root))
    assert event("UserPromptSubmit", session="old-team", prompt="Continue") is None

    scoped = "src/pricing"
    question_args = ("decision", "hold", "Which price policy?", "--scope", scoped,
                     "--options", "A", "B", "--recommend", "A")
    hold = json.loads(run(*question_args))
    assert hold == json.loads(run(*question_args))
    assert json.loads(run("decision", "status"))["state"] == "pending"
    blocked = event("PreToolUse", session="live-edit", target=scoped + "/Pricing.java")["hookSpecificOutput"]
    assert hold["id"] in blocked["permissionDecisionReason"]
    assert event("PreToolUse", session="live-edit", target="src/pricing-old/Pricing.java") is None
    run("decision", "resolve", hold["id"], "C", "--authority", "test owner response", ok=False)
    assert denied(session="live-edit", target=scoped + "/Pricing.java")
    resolved = json.loads(run("decision", "resolve", hold["id"], "B", "--authority", "test owner response"))
    assert resolved["selection"] == "B"
    assert event("PreToolUse", session="live-edit", target=scoped + "/Pricing.java") is None

    feedback_chat, active_turn = "steering-test", "work-in-progress"
    initial = "Проверь всё в примере с аукционом"
    extra = "Покажи характеристики экипировки и проверь повтор после частичной оплаты."
    assert "For this broad audit" in note(event("UserPromptSubmit", session=feedback_chat, turn_id=active_turn,
                                               prompt=initial))
    rollout = root / "steering.jsonl"

    def item(message, chat=feedback_chat, kind="UserMessage", message_id=None):
        return json.dumps({"type": "event_msg", "payload": {"type": "item_completed", "thread_id": chat,
            "turn_id": active_turn, "item": {"type": kind, "id": message_id, "content": [{"text": message}]}}},
            ensure_ascii=False)

    later = item("Also check the stored receipt.")
    rollout.write_text("\n".join((item(initial), item(extra), item("Other chat", chat="elsewhere"),
                                   item("Assistant reply", kind="AgentMessage"), later[:30])), encoding="utf-8")
    stop = dict(session=feedback_chat, turn_id=active_turn, transcript_path=str(rollout))
    withheld = event("Stop", **stop)
    assert withheld["decision"] == "block" and "unchecked user feedback" in withheld["reason"]
    assert event("Stop", **stop, stop_hook_active=True) is None
    tracking = ("notes", "--session", feedback_chat, "--transcript", str(rollout))
    page = json.loads(run(*tracking, "list"))
    assert [row["text"] for row in page["notes"]] == [initial, extra]
    audit_id, extra_id = [row["id"] for row in page["notes"]]
    assert json.loads(run(*tracking, "check", ok=False))["pending_count"] == 2
    sections = json.loads(run(*tracking, "show", str(extra_id)))["parts"]
    assert [section["part"] for section in sections] == [1, 2] and "частичной оплаты" in sections[1]["text"]
    run(*tracking, "review", "-", raw=json.dumps([{"id": audit_id, "dismissed": "ordinary note"}]), ok=False)
    proof = root / "auction-check.log"
    proof.write_text("ordinary purchase passed\npartial purchase and retry passed\ncutoff passed\n", encoding="utf-8")
    normal = {"path": proof.name, "line": 1, "contains": "ordinary purchase passed"}
    retry = {"path": proof.name, "line": 2, "contains": "partial purchase and retry passed"}
    cutoff = {"path": proof.name, "line": 3, "contains": "cutoff passed"}
    partial = {"id": extra_id, "items": [{"part": 1, "key": "stats", "request": "Show equipment stats",
                                          "status": "open", "evidence": "staging only"}]}
    summary = json.loads(run(*tracking, "review", "-", raw=json.dumps([partial])))
    assert summary["missing_parts"][str(extra_id)] == [2]
    assert json.loads(run(*tracking, "check", str(extra_id), ok=False))["state"] == "needs_review"
    bad = {"id": extra_id, "items": [{"part": 2, "request": "Retry partial payment",
                                     "status": "verified", "evidence": "missing-receipt.log"}]}
    run(*tracking, "review", "-", raw=json.dumps([bad]), ok=False)
    reviews = [{"id": audit_id, "items": [{"request": "Inspect auction paths", "status": "verified",
                                          "evidence": normal}],
                "audit": {"normal": {"status": "verified", "evidence": normal}}},
               {"id": extra_id, "items": [{"part": 2, "request": "Retry partial payment", "status": "verified",
                                          "evidence": retry}]}]
    summary = json.loads(run(*tracking, "review", "-", raw=json.dumps(reviews)))
    assert summary["open"] == [extra_id] and summary["missing_audit"][str(audit_id)] == [
        "boundary", "alternatives", "recovery"]
    assert [entry["part"] for entry in json.loads(run(*tracking, "show", str(extra_id)))["review"]["items"]] == [1, 2]
    assert json.loads(run(*tracking, "check", ok=False))["state"] == "needs_review"
    reviews[0]["audit"].update(boundary={"status": "verified", "evidence": cutoff},
                               alternatives={"status": "na", "evidence": "only one entry route in scope"},
                               recovery={"status": "verified", "evidence": retry})
    assert json.loads(run(*tracking, "review", "-", raw=json.dumps(reviews)))["state"] == "open"
    assert json.loads(run(*tracking, "check", str(audit_id)))["state"] == "ready"
    previous_proof = proof.read_text(encoding="utf-8")
    proof.write_text(previous_proof.replace("cutoff passed", "cutoff failed"), encoding="utf-8")
    assert str(audit_id) in json.loads(run(*tracking, "check", str(audit_id), ok=False))["invalid_evidence"]
    proof.write_text(previous_proof, encoding="utf-8")
    assert event("Stop", **stop) is None
    with rollout.open("a", encoding="utf-8") as output:
        output.write(later[30:] + "\n")
    assert [row["text"] for row in json.loads(run(*tracking, "list"))["notes"]] == ["Also check the stored receipt."]
    assert json.loads(run(*tracking, "check", ok=False))["total"] == 3
    portable = ("notes", "--session", "portable-test")
    note_args = ("add", "Add a manual follow-up", "--source", "owner-1")
    assert json.loads(run(*portable, *note_args))["total"] == 1
    assert json.loads(run(*portable, *note_args))["total"] == 1
    repeated_chat = "repeated-test"
    repeated = ("notes", "--session", repeated_chat)
    request = "Check that the receipt survives."
    event("UserPromptSubmit", session=repeated_chat, prompt=request)
    first = json.loads(run(*repeated, "list"))["notes"][0]["id"]
    accepted = {"id": first, "items": [{"request": request, "status": "verified", "evidence": normal}]}
    assert json.loads(run(*repeated, "review", "-", raw=json.dumps([accepted])))["state"] == "ready"
    event("UserPromptSubmit", session=repeated_chat, prompt=request)
    event("UserPromptSubmit", session=repeated_chat, prompt=request, message_id="next-message")
    event("UserPromptSubmit", session=repeated_chat, prompt=request, message_id="next-message")
    repeats = root / "repeats.jsonl"
    copies = [item(request, chat=repeated_chat, message_id=oid) for oid in ("first", "second", "next-message", "next-message")]
    repeats.write_text("\n".join(copies) + "\n", encoding="utf-8")
    replay = ("notes", "--session", repeated_chat, "--transcript", str(repeats))
    pending = json.loads(run(*replay, "check", ok=False))
    assert (pending["total"], pending["pending_count"]) == (3, 2)
    assert json.loads(run(*replay, "check", ok=False)) == pending
    checkpoint = root / ".loomharness" / "checkpoint.json"
    checkpoint.parent.mkdir(exist_ok=True)
    checkpoint.write_text("{}", encoding="utf-8")
    assert "history.py checkpoint" in note(event("SessionStart", source="compact"))
    checkpoint.unlink()
    subprocess.run([sys.executable, "-I", "-X", "utf8", str(script.with_name("team.py")), "init",
                    "--goal", "Review first request", "--simple-model", "simple", "--strong-model", "strong"],
                   env=env, cwd=root, check=True, capture_output=True)
    # A previously notified team chat gets the corrected handoff once on its next prompt.
    old_key = "team-org-v5\0already-open\0" + os.path.normcase(str(root.resolve()))
    with closing(sqlite3.connect(Path(env["CODEX_HOME"]) / "loomharness/projects.sqlite3")) as db, db:
        db.execute("INSERT INTO delegation_notices VALUES (?)", (hashlib.sha256(old_key.encode()).digest(),))
    team_hint = note(event("UserPromptSubmit", **old_chat))
    assert "team.py intake" in team_hint and "The coordinator asks the owner" in team_hint
    assert "interactive model-choice flow" not in team_hint
    assert event("UserPromptSubmit", **old_chat) is None
    assert "Project hooks enabled." in note(event("UserPromptSubmit",session="overlapping",prompt="нет"))
    legacy = Path(fixture)/"legacy"
    (legacy/".codex").mkdir(parents=True)
    (legacy/".codex/harness.enabled").touch()
    assert by_request in note(event("SessionStart",cwd=legacy))
    event("UserPromptSubmit",prompt="Отключи хуки LoomHarness",cwd=legacy)
    assert event("SessionStart",cwd=legacy) is None
    run("disable")
    assert event("PreToolUse") is None
    run("enable")
    run("enable")
    assert "Outside a Git repository" in run("status")
    # The project is a team board now, so the hint version changed: the first
    # SessionStart of this chat gets the updated hint once, a repeat none.
    startup = note(event("SessionStart"))
    assert event("SessionStart") is None
    assert "scripts/view.py" in startup and "loomharness" in startup and by_request in startup
    assert "Git:" not in startup
    assert event("Stop") is None
    assert event("UserPromptSubmit", prompt="Read the logs and report the errors") is None
    assert denied(target="docs/features.json")
    assert event("PreToolUse", target="docs/readme.md") is None
    run("read", "missing.log", ok=False)
    evidence = root / "verification Ω.log"
    evidence.write_text("Start\nC1 PASS\nNoise\nC1 FAIL\n", encoding="utf8")
    (root / ".codex").mkdir(exist_ok=True)
    (root / ".codex/harness-plan.json").write_text(json.dumps({"state_files": ["tracking/decisions.csv"]}))
    decisions = root / "tracking/decisions.csv"
    decisions.parent.mkdir()
    decisions.write_text("id,status\n1,approved\n")
    assert denied(target=str(decisions))
    assert event("PreToolUse", target="tracking/summary.csv") is None
    run("read", str(decisions), ok=False)
    run("read", evidence.name, "--find", "C2", ok=False)
    assert denied()
    page = run("read", evidence.name, "--find", "C1", "--lines", "1")
    assert "2: C1 PASS" in page and "--start 4" in page and "Noise" not in page
    assert not event("PreToolUse")
    assert event("PreToolUse", target=str(decisions)) is None
    assert run("read", evidence.name, "--find", "C1", "--start", "4").strip() == "4: C1 FAIL"
    assert run("read", evidence.name, "--find", "C1").splitlines() == ["2: C1 PASS", "4: C1 FAIL"]
    evidence.write_text("C1 done\nC2 done\n", encoding="utf8")
    run("read", evidence.name, "--start", "10", ok=False)
    assert denied()
    assert "2: C2 done" in run("read", evidence.name, "--start", "2", "--lines", "1")
    assert event("PreToolUse") is None
    assert denied(session="other-thread")
    evidence.write_text("new result", encoding="utf8")
    assert denied()
    run("read", evidence.name)
    receipts, = temp.glob("codex-harness-evidence*")
    receipt, = receipts.iterdir()
    old = json.loads(receipt.read_text())
    old["at"] -= 1900
    receipt.write_text(json.dumps(old))
    assert denied()
    subprocess.run(["git", "init", "-q", "-b", "test-harness"], cwd=root, check=True)
    sub = root / "subdir"
    sub.mkdir()
    assert denied(cwd=sub)
    (root / "AGENT_STOP").touch()
    assert denied(tool="Bash")
    assert denied(tool="apply_patch", target="docs/readme.md")
    stopped = note(event("SessionStart"))
    assert "AGENT_STOP" in stopped and by_request not in stopped
    assert by_request not in note(event("UserPromptSubmit", prompt="Включи хуки LoomHarness"))
    run("read", evidence.name, ok=False)
    (root / "AGENT_STOP").unlink()
    assert "test-harness" in run("status")
    assert "test-harness" in event("Stop")["systemMessage"]
    print("PASS: inactive folder, idempotent enable, Git and non-Git, session start and stop, "
          "patch selection, evidence content, isolation, expiry, changes, AGENT_STOP and resume.")
