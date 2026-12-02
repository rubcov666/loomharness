"""Codex project choices and local task checks."""

import argparse
import base64
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import closing, nullcontext

try:
    import hk
except ImportError:  # python -I excludes the script directory from sys.path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import hk


MARKER = Path(".codex/harness.enabled")
STATE_FILES = {"state.json", "features.json", "test-results.json"}
PATCH_PATH = re.compile(r"^\*\*\* (?:Add File|Delete File|Update File|Move to): (.+)$", re.M)
FRESH_SECONDS = 30 * 60
QUESTION = "Enable LoomHarness hooks for this project?"
CODEX_EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "Stop")
# Recognize an outstanding setup question from earlier localized installations.
LEGACY_QUESTION = "Включить хуки LoomHarness для этого проекта?"
CHOICE_LINE = "`LoomHarness on` / `LoomHarness off`"
REPLY_LANGUAGE = ("Reply in the language of the user's request unless they specify another. "
                  "For code-only input or a brief acknowledgment, keep the conversation language.")
ENABLE_LABEL = "Enable LoomHarness"
DISABLE_LABEL = "Keep LoomHarness off"
SETUP_CLIENTS = ("codex", "claude", "gemini", "antigravity", "opencode")
QUESTION_TOOLS = {
    "codex": "request_user_input_async or request_user_input",
    "claude": "AskUserQuestion",
    "gemini": "ask_user",
    "opencode": "question",
}
DIRECT_CHOICES = {
    "enable loomharness hooks": True, "disable loomharness hooks": False,
    "loomharness on": True, "loomharness off": False,
    "включи хуки loomharness": True, "отключи хуки loomharness": False,
    # Keep matching explicit commands from workspaces using the former name.
    "включи хуки харнесса": True, "отключи хуки харнесса": False,
}
ANSWERS = {"да": True, "нет": False, "yes": True, "no": False}
WORKER_DECISIONS = (
    "Check assumptions against project evidence, including the baseline or time window of a target. "
    "Send unresolved material choices to the coordinator with viable "
    "options and a recommendation before dependent edits. Include the tradeoffs and wait for the owner's choice. "
    "Continue independent work."
)
SKILL_HINT = (
    "Use $loomharness for long tasks. Spawn an ad hoc temporary subagent only on an explicit request in this task. "
    "Read only the needed slice at the source (rg -n -C 2 for text). Search tool names, then fetch the exact schema. "
    "Allow 30 seconds for short calls. Check a failed write's outcome before retrying. "
)


def read_review_fallback():
    # Keep an existing opt-in fallback for clients that cannot inherit settings.
    try:
        raw = (data_directory() / "delegation.json").read_text(encoding="utf8")
        name = json.loads(raw).get("read_review")
        if isinstance(name, str) and re.fullmatch(r"[\w.:-]{1,80}", name):
            return name
    except (OSError, ValueError, AttributeError):
        pass
    return None


def view_command():
    argv = [Path(sys.executable).resolve().as_posix(), "-I", "-X", "utf8",
            Path(__file__).resolve().with_name("view.py").as_posix()]
    if os.name == "nt":
        return "& " + " ".join("'" + arg.replace("'", "''") + "'" for arg in argv)
    return shlex.join(argv)


def data_directory():
    return hk.kit_home()


def profile_board(root):
    key = hashlib.sha256(os.fsencode(os.path.normcase(str(root.resolve())))).hexdigest()
    profile = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return hk.kit_home(profile) / "teams" / (key + ".sqlite3")


def team_board(root):
    # Hooks, direct CLI calls and launchers all enter through the same profile name.
    # Resolve it before opening SQLite so every caller uses the same WAL and lock files.
    return profile_board(root).resolve()


def board_storage(root, bind_workspace):
    entry = profile_board(root)
    local = root.resolve() / ".loomharness" / "data" / "teams" / entry.name
    if bind_workspace:
        if local.exists() and entry.is_file() and not local.samefile(entry):
            raise ValueError("two existing boards; inspect their tasks before choosing a location")
        if not entry.is_symlink() and not entry.exists():
            local.parent.mkdir(parents=True, exist_ok=True)
            entry.parent.mkdir(parents=True, exist_ok=True)
            # Creating the alias competes atomically with a concurrent first init. Never replace a database.
            try:
                entry.symlink_to(local)
            except FileExistsError:
                pass
    path = team_board(root)
    if bind_workspace and local.is_file() and path.is_file() and not local.samefile(path):
        raise ValueError("two existing boards; inspect their tasks before choosing a location")
    return {"location": "workspace" if path == local.resolve() else "profile",
            "path": str(path), "exists": path.is_file()}


def board_settings(root):
    path = team_board(root)
    if not path.is_file():
        return False, None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as team:
        names = {r[0] for r in team.execute("SELECT name FROM sqlite_master WHERE name IN ('project','git_policy')")}
        policy = team.execute("SELECT mode,directory FROM git_policy WHERE id=1").fetchone() if "git_policy" in names else None
        has_team = "project" in names and team.execute("SELECT 1 FROM project LIMIT 1").fetchone() is not None
        return has_team, policy


def selected_git_status(root, board=None):
    _, policy = board if board is not None else board_settings(root)
    if policy and policy[0] == "none":
        return ""
    target = Path(policy[1]) if policy else root
    return git_status(target) if target.is_dir() and in_git_worktree(target) else ""


def open_preferences():
    base = hk.profile_home()
    base.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(base / "projects.sqlite3", timeout=3)
    db.execute("CREATE TABLE IF NOT EXISTS projects (root TEXT PRIMARY KEY, enabled INTEGER NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS questions (session TEXT PRIMARY KEY, root TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS delegation_notices (receipt BLOB PRIMARY KEY) WITHOUT ROWID")
    return db


def read_preferences():
    path = hk.profile_home() / "projects.sqlite3"
    if not path.is_file():
        return nullcontext(None)
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def project_choice(db, cwd, *, reading_from_subdir=False):
    # Hook cwd is the session's working directory. Two selected non-Git folders
    # are separate projects, even when one is nested inside the other.
    scope = cwd
    directories = []
    for directory in (cwd, *cwd.parents):
        directories.append(directory)
        if (directory / ".git").exists():
            scope = directory
            break
    for directory in directories:
        legacy = (directory / MARKER).is_file()
        if directory != scope and not legacy and not reading_from_subdir:
            continue
        if db is not None:
            row = db.execute("SELECT enabled FROM projects WHERE root=?", (os.path.normcase(str(directory)),)).fetchone()
            if row is not None:
                return directory, bool(row[0])
        if legacy:
            return directory, True
    return scope, None


def context(event_name, message):
    return {"hookSpecificOutput": {"hookEventName": event_name, "additionalContext": message}}


def workflow_prefix(version):
    return f"LoomHarness {version} workflow."


def workflow_notice(version):
    policy = Path(__file__).resolve().parents[1] / "references" / "active-workflow.md"
    return workflow_prefix(version) + " " + " ".join(policy.read_text(encoding="utf-8").split())


def workflow_store(root, *, read_only=False):
    # Tool calls can write project state inside client sandboxes without writing the profile.
    path = root / ".loomharness" / "data" / "workflow.sqlite3"
    if read_only:
        if not path.is_file():
            return nullcontext(None)
        return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1))
    path.parent.mkdir(parents=True, exist_ok=True)
    return closing(sqlite3.connect(path, timeout=1))


def workflow_scope(root, session, version, board):
    has_team, policy = board
    scope = ["team" if has_team else "project", bool(policy), version, session, os.path.normcase(str(root))]
    return hashlib.sha256(json.dumps(scope).encode("utf-8")).digest()


def delivered_workflow(root, session):
    if session:
        with workflow_store(root, read_only=True) as db:
            if db is not None and db.execute("SELECT 1 FROM sqlite_master WHERE name='workflow_deliveries'").fetchone():
                return db.execute("SELECT version,source,at,scope FROM workflow_deliveries WHERE session=?",
                                  (session,)).fetchone()
    return None


def remember_workflow(root, session, version, source, scope):
    with workflow_store(root) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS workflow_deliveries (
            session TEXT PRIMARY KEY, version TEXT, source TEXT, at REAL, scope BLOB) WITHOUT ROWID""")
        return db.execute("""INSERT INTO workflow_deliveries VALUES(?,?,?,?,?)
            ON CONFLICT(session) DO UPDATE SET version=excluded.version,source=excluded.source,
                at=excluded.at,scope=excluded.scope
            WHERE workflow_deliveries.version<>excluded.version""",
            (session, version, source, time.time(), scope)).rowcount


def session_hint(db, root, session, *, source="session", only_if_new=False, board=None, compact=False):
    if (root / "AGENT_STOP").exists():
        return "AGENT_STOP: stop work and report status in the user's language."
    has_team, policy = board if board is not None else board_settings(root)
    version = hk.version()
    previous = None
    if session:
        try:
            previous = delivered_workflow(root, session)
        except (OSError, sqlite3.Error):
            pass
        compact |= bool(previous and previous[0] != version)
        receipt = workflow_scope(root, session, version, (has_team, policy))
        if only_if_new and previous and previous[3] == receipt:
            return None
        inserted = db.execute("INSERT OR IGNORE INTO delegation_notices VALUES (?)", (receipt,)).rowcount
        if only_if_new and not inserted:
            return None
    notice = ""
    if not previous or previous[0] != version or not only_if_new:
        notice = workflow_notice(version)
        if session:
            try:
                if not remember_workflow(root, session, version, source, receipt) and only_if_new:
                    notice = ""
            except (OSError, sqlite3.Error):
                pass  # The profile's scope receipt still deduplicates hook context.
    if compact:
        return notice or None
    if has_team:
        team_hint = ("Run team.py intake to find your role. The coordinator is the product manager. Use team.py native status "
                     "in Codex and dispatch ready cards to named role agents before quick independent work. "
                     "Workers claim tickets and report blockers. The coordinator asks the owner and wakes the reviewer "
                     "on a submitted revision (references/team.md). ")
    else:
        team_hint = ("Handle a quick task here. For substantive work with authorized delegation, run team.py native intake "
                     "in Codex with named agent tools, or team.py intake with the configured driver elsewhere. "
                     "For stage=new, run init --goal GOAL --cards - with scoped role cards. Use the coordinator's current "
                     "model when available. Reserve the first ready card with dispatch, then start or reuse its exact role "
                     "through the host tool before doing quick independent work. If the host cannot delegate, work locally. "
                     "See references/team.md for the card format. ")
    git_hint = ""
    if not policy:
        git_hint = "At first planning, confirm the project's Git choice and save it with team.py git-choice. "
    delegation = (
        "Use your current model for requested subagents. Match your reasoning for complex work and use one lower supported level "
        "for quick work. In Codex, use team.py agent-profile (add --quick for quick work) to resolve settings at dispatch. "
        "Inherit missing settings and the Codex host's speed setting. For overrides, use fork_turns=none. "
        "Send the criterion and relevant files. "
    )
    if fallback := read_review_fallback():
        delegation += f"If current settings cannot be resolved or inherited, the configured read-only fallback is {fallback}. "
    return ((notice + " " if notice else "") + REPLY_LANGUAGE + " " + team_hint + git_hint + SKILL_HINT + delegation +
            "Before a deployment or heavy build or test, use context.py resources and a guarded start --heavy. "
            "Use the shared snapshot. When work is deferred, keep ready work queued and switch to a quick planned task. "
            "Append the file path to the command below. Use --start/--lines for lines, --find for text, "
            "--fingerprint for SHA-256, --fields for JSON fields.\n"
            + view_command() + "\n")


def refresh_needed(root, session):
    if not session:
        return False
    try:
        delivered = delivered_workflow(root, session)
    except (OSError, sqlite3.Error):
        return False
    return not delivered or delivered[0] != hk.version()


def tool_workflow(cwd, session, source):
    """Return one compact policy update to an already-open tool caller."""
    if not session:
        return None
    try:
        with read_preferences() as db:
            root, enabled = project_choice(db, cwd)
        if enabled and not (root / "AGENT_STOP").exists() and refresh_needed(root, session):
            version = hk.version()
            notice = workflow_notice(version)
            scope = workflow_scope(root, session, version, board_settings(root))
            if remember_workflow(root, session, version, source, scope):
                if source.startswith("team ") and re.fullmatch(r"[a-fA-F0-9-]{36}", session):
                    feedback_needs_review(root, session, use_index=True)
                return notice
    except (OSError, sqlite3.Error):
        # A sandboxed read-only tool can still return its normal result.
        return None


def activation_prompt(client):
    tool = QUESTION_TOOLS.get(client)
    tool_hint = f"On this host, prefer {tool} if exposed. " if tool else ""
    activation = f"setup --cli {client} --activate" if client in SETUP_CLIENTS else "enable"
    return (
        f"Present this question in the user's language using the host's selectable input tool: {QUESTION} "
        + tool_hint
        + f"Show the two translated choices {ENABLE_LABEL} and {DISABLE_LABEL}. "
        f"Wait for the submitted choice. For Enable, run the installed harness.py {activation}. "
        "For Keep off, run harness.py disable. Treat a dismissal as no selection. "
        f"Use the text question with {CHOICE_LINE} only when selectable input is unavailable. "
        "Ignore quotes and attachments. Skip projectless or background chats."
    )


def choice_message(enabled):
    return "LoomHarness hooks enabled for this project." if enabled else "LoomHarness hooks disabled for this project."


def is_setup_question(message):
    # Other translations offer the same two explicit commands. A bare yes/no
    # must refer to a recognized question, never to a quote or another prompt.
    question = message.strip().removesuffix("\n" + CHOICE_LINE).strip()
    return question.strip("*«»\"").strip() in (QUESTION, LEGACY_QUESTION)


def save_choice(db, root, enabled):
    key = os.path.normcase(str(root))
    db.execute("INSERT INTO projects VALUES (?, ?) ON CONFLICT(root) DO UPDATE SET enabled=excluded.enabled",
               (key, enabled))


def history_notice(db, root, session, client, usage):
    if not usage:
        return None
    try:
        decision = hk.load("history")["budget"](**usage)
    except (ValueError, TypeError):
        return None
    if decision["action"] == "measure":
        return None
    identity = hashlib.sha256(json.dumps([str(root), session, client]).encode()).digest()
    db.execute("CREATE TABLE IF NOT EXISTS history_notices (session BLOB PRIMARY KEY, policy TEXT NOT NULL)")
    if decision["action"] != "compact":
        db.execute("DELETE FROM history_notices WHERE session=?", (identity,))
        return None
    policy = f"{usage['window_tokens']}/{decision['trigger_tokens']}"
    changed = db.execute("INSERT INTO history_notices VALUES (?, ?) ON CONFLICT(session) DO UPDATE "
                         "SET policy=excluded.policy WHERE policy!=excluded.policy", (identity, policy)).rowcount
    if changed:
        why = ("Make room for the next reply." if decision["reason"] == "context_window_pressure"
               else f"Compaction pays off at call {decision['break_even_calls']}.")
        return (f"Context reached {decision['trigger_tokens']} tokens. {why} Target {decision['target_tokens']}. "
                "Keep requirements, open questions, and source links. Use the client's compaction method "
                "in references/history.md and check the next input size.")
    return None


def record_feedback(root, session, turn, prompt, message_id=None):
    try:
        feedback = hk.load("feedback")
        with workflow_store(root) as state, state:
            feedback["schema"](state)
            source = f"event:{message_id}" if isinstance(message_id, str) and message_id else None
            return feedback["capture"](state, session, prompt, turn=turn, source=source)
    except (OSError, sqlite3.Error):
        return False


def feedback_needs_review(root, session, *, turn=None, transcript=None, use_index=False):
    if not session:
        return False
    try:
        feedback = hk.load("feedback")
        synchronize = bool(transcript or use_index)
        with workflow_store(root, read_only=not synchronize) as state:
            if state is None:
                return False
            with state:
                if synchronize:
                    state.execute("BEGIN IMMEDIATE")
                    feedback["schema"](state)
                    feedback["sync_rollout"](state, session, Path(transcript) if transcript else None)
                elif not state.execute("SELECT 1 FROM sqlite_master WHERE name='owner_feedback'").fetchone():
                    return False
                proof = hk.load("evidence")["Evidence"](root)
                return feedback["stop_needs_review"](state, session, turn, proof)
    except (OSError, ValueError, sqlite3.Error):
        return False


def prompt_submitted(db, cwd, session, prompt, *, client=None, usage=None, turn="", message_id=None):
    name = "UserPromptSubmit"
    answer = " ".join(prompt.casefold().split()).rstrip(".!")
    # A bare yes/no is eligible only directly after our own question in this chat.
    # Serialize the lookup and the answer so an older chat cannot undo a saved choice.
    db.execute("BEGIN IMMEDIATE")
    root, enabled = project_choice(db, cwd)
    key = os.path.normcase(str(root))
    pending = db.execute("SELECT root FROM questions WHERE session=?", (session,)).fetchone()
    db.execute("DELETE FROM questions WHERE session=?", (session,))
    if answer in DIRECT_CHOICES:
        enabled = DIRECT_CHOICES[answer]
    elif pending == (key,) and answer in ANSWERS:
        if enabled is None:
            enabled = ANSWERS[answer]
    else:
        if pending == (key,) and enabled is None:
            return context(name, "Interpret the user's own reply. Run enable or disable only for a clear choice. "
                           "Otherwise clarify in the user's language.")
        if enabled is None and client == "opencode" and answer and answer not in ANSWERS:
            # The OpenCode bridge first sees the chat at prompt submission.
            request = hashlib.sha256(f"activation\0{session}\0{key}".encode("utf-8")).digest()
            if db.execute("INSERT OR IGNORE INTO delegation_notices VALUES (?)", (request,)).rowcount:
                return context(name, activation_prompt(client))
        # An already-open chat may still have the previous release's startup instructions.
        hint = session_hint(db, root, session, source=name, only_if_new=True) if enabled else None
        db.commit()
        parts = [hint] if hint else []
        if enabled and record_feedback(root, session, turn, prompt, message_id):
            parts.append("For this broad audit, cover the normal case, boundaries, alternate paths and recovery. "
                         "Record evidence or explain inapplicability with notes review before notes check.")
        if usage and enabled and not (root / "AGENT_STOP").exists():
            if notice := history_notice(db, root, session, client, usage):
                parts.append(notice)
        if enabled and len(prompt) <= 120 and not (root / "AGENT_STOP").exists():
            # Codex invokes the helper with -I. Load only the installed sibling.
            # Plan excerpts are an optimization; a failure here must not break the hook.
            try:
                plan = hk.load("plan")
                if excerpts := plan["for_prompt"](root, prompt):
                    parts.append(excerpts)
            except (OSError, ValueError, KeyError, TypeError):
                pass
        return context(name, "\n".join(parts)) if parts else None
    save_choice(db, root, enabled)
    message = ("Project hooks " + ("enabled." if enabled else "disabled.") +
               " Briefly confirm in the user's language and continue their task.")
    if enabled:
        message += " " + session_hint(db, root, session, source=name)
    return context(name, message)


def find_git():
    directories = [Path(p) for p in os.get_exec_path() if os.path.isabs(p)]
    if os.name == "nt":
        directories.append(Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/cmd")
    program = "git.exe" if os.name == "nt" else "git"
    for directory in directories:
        executable = directory / program
        if executable.is_file() and os.access(executable, os.X_OK):
            return executable
    return None


def in_git_worktree(root):
    return bool(os.environ.get("GIT_DIR")) or any((p / ".git").exists() for p in (root, *root.parents))


GIT_STATUS_TTL = 60.0


def git_stamps(root):
    # Cheap cache invalidation: init, commit, checkout or staging touches one of
    # these mtimes. Caveat: editing the content of a tracked file does not change
    # any of them, so the changed-files counter can lag up to GIT_STATUS_TTL.
    stamps = []
    for candidate in (root, root / ".git", root / ".git" / "HEAD", root / ".git" / "index"):
        try:
            stamps.append(candidate.stat().st_mtime_ns)
        except OSError:
            stamps.append(None)
    return stamps


def git_status_cache():
    path = data_directory() / "git-status.json"
    try:
        data = json.loads(path.read_text(encoding="utf8"))
        return path, data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return path, {}


def write_git_status_cache(path, cache):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent,
                                         delete=False) as handle:
            json.dump(cache, handle, ensure_ascii=False)
            temp = Path(handle.name)
        temp.replace(path)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except (OSError, UnboundLocalError):
            pass


def run_git_status(git, root):
    try:
        result = subprocess.run(
            [str(git), "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(root),
             "status", "--porcelain=v1", "--branch", "--untracked-files=normal"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=6,
            env={**os.environ, "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return "Could not read Git status."
    if result.returncode:
        return "Outside a Git repository." if "not a git repository" in result.stderr else "Git status unavailable."
    lines = result.stdout.splitlines()
    if not lines:
        return "Git status unavailable."
    return f"Git: {lines[0].removeprefix('## ')}. Modified and new files: {len(lines) - 1}."


def git_status(root):
    git = find_git()
    if git is None:
        return "Git unavailable."
    key = os.path.normcase(str(root))
    stamps = git_stamps(root)
    cache_file, cache = git_status_cache()
    entry = cache.get(key)
    if entry and entry.get("stamps") == stamps and time.time() - entry.get("at", 0) < GIT_STATUS_TTL:
        return entry["message"]
    message = run_git_status(git, root)
    if len(cache) > 500:
        cache = {}
    cache[key] = {"stamps": stamps, "at": time.time(), "message": message}
    write_git_status_cache(cache_file, cache)
    return message


def receipt_path(root, session, *, create=False):
    key = os.path.normcase(str(root)) + "\0" + session
    name = "codex-harness-evidence"
    if os.name == "posix":
        name += f"-{os.getuid()}"
    directory = Path(tempfile.gettempdir()) / name
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    if os.name == "posix":
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError(f"Expected a private temporary directory with mode 0700: {directory}")
    return directory / hashlib.sha256(key.encode()).hexdigest()


def file_signature(stat):
    return [stat.st_size, stat.st_mtime_ns]


def cached_digest(path):
    # Review and delivery verify the submitted bytes even when a replacement
    # preserved size and mtime. Keep the entry point used by existing callers.
    return hk.load("view")["fingerprint"](path)


def configured_state_files(root):
    if not (root / ".codex/harness-plan.json").is_file():
        return set()
    names = hk.load("plan")["project_config"](root).get("state_files")
    if not isinstance(names, list):
        return set()
    paths = set()
    for name in names:
        if not isinstance(name, str) or not re.fullmatch(r"[\w ./-]{1,240}", name):
            continue
        if any(not part or part.startswith(".") for part in name.split("/")):
            continue
        try:
            path = (root / name).resolve()
        except (OSError, RuntimeError):
            continue
        if path.is_relative_to(root):
            paths.add(path)
    return paths


def read_evidence(root, args):
    session = hk.session_id()
    if not session:
        raise ValueError("Run read from the active Codex project chat.")
    if (root / "AGENT_STOP").exists():
        raise ValueError("AGENT_STOP has paused activity.")
    path = Path(args.path).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Select a regular evidence file inside the project directory.")
    if path.name.lower() in STATE_FILES | {"handoff.md", "status.md", "session.md"} or path in configured_state_files(root):
        raise ValueError("Select a verification report or the resulting artifact.")
    if args.find is not None and not args.find.strip():
        raise ValueError("Supply nonempty search text.")
    limit = args.lines if args.lines is not None else (12 if args.find is not None else 40)
    if args.start < 1 or not 1 <= limit <= 500:
        raise ValueError("Use a positive start line and a line count from 1 to 500.")
    next_match = None
    with path.open(encoding="utf-8-sig") as handle:
        before = file_signature(os.fstat(handle.fileno()))
        numbered = enumerate(itertools.islice(handle, args.start - 1, None), args.start)
        if args.find is None:
            lines = list(itertools.islice(numbered, limit))
        else:
            matches = ((number, line) for number, line in numbered if args.find in line)
            lines = list(itertools.islice(matches, limit))
            next_match = next(matches, None)
            if not lines:
                raise ValueError("No matches. Refine the query or read a line range.")
        if not any(s.strip() for _, s in lines) or any("\x00" in s for _, s in lines):
            raise ValueError("The excerpt is empty or contains binary data.")
        if before != file_signature(os.fstat(handle.fileno())):
            raise ValueError("The file changed during the read. Check it again.")
    clipped = False
    for number, line in lines:
        line = line.rstrip()
        if len(line) > 440:
            line = line[:435] + " […]"
            clipped = True
        print(f"{number}: {line}")
    if clipped:
        print("Long lines are truncated.")
    if next_match:
        print(f"More matches. Continue this search with --start {next_match[0]}.")
    sys.stdout.flush()
    receipt = receipt_path(root, session, create=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=receipt.parent, delete=False) as handle:
        json.dump({"file": str(path), "signature": before, "at": time.time()}, handle)
    Path(handle.name).replace(receipt)


def fresh_evidence(root, session, protected):
    if not session:
        return False
    try:
        data = json.loads(receipt_path(root, session).read_text(encoding="utf8"))
        path = Path(data["file"]).resolve(strict=True)
        return (path.is_relative_to(root) and path.is_file() and path not in protected
                and 0 <= time.time() - data["at"] < FRESH_SECONDS
                and file_signature(path.stat()) == data["signature"])
    except (KeyError, OSError, ValueError, TypeError):
        return False


def deny(reason):
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


GATE_TOOLS = {"apply_patch", "edit_file"}
SHELL_TOOLS = {"Bash", "bash", "exec_command", "run_shell_command"}


def patch_targets(cwd, tool_input):
    # Codex patches encode destinations in patch text. Other editors (Claude
    # Edit/Write/MultiEdit and Gemini write_file/replace) supply explicit
    # path fields, sometimes inside a list of edits.
    targets = []
    if not isinstance(tool_input, dict):
        return targets
    command = tool_input.get("command", "")
    if command:
        targets = [cwd / p.strip() for p in PATCH_PATH.findall(command)]
    else:
        for key in ("file_path", "path", "notebook_path"):
            value = tool_input.get(key)
            if isinstance(value, str) and value:
                targets.append(cwd / value)
        for edit in tool_input.get("edits") or []:
            if isinstance(edit, dict) and isinstance(edit.get("file_path"), str):
                targets.append(cwd / edit["file_path"])
    return targets


def on_event(db, event):
    cwd = Path(event["cwd"]).resolve()
    name = event["hook_event_name"]
    session = event.get("session_id", "")
    if name == "UserPromptSubmit" and session:
        return prompt_submitted(db, cwd, session, event.get("prompt", ""),
                                client=event.get("client"), usage=event.get("context_usage"),
                                turn=event.get("turn_id") or "", message_id=event.get("message_id"))
    root, enabled = project_choice(db, cwd)
    if enabled is None:
        if name == "SessionStart":
            return context(name, activation_prompt(event.get("client")))
        if name == "Stop" and session and is_setup_question(event.get("last_assistant_message") or ""):
            db.execute("INSERT INTO questions VALUES (?, ?) ON CONFLICT(session) DO UPDATE SET root=excluded.root",
                       (session, os.path.normcase(str(root))))
        return None
    if not enabled:
        return None
    if name == "SessionStart":
        board = board_settings(root)
        hint = session_hint(db, root, session, source=name, only_if_new=True, board=board)
        if hint:
            status = selected_git_status(root, board=board)
            if status:
                hint += " " + status
        if (event.get("source") in {"compact", "resume"} and not (root / "AGENT_STOP").exists()
                and (root / ".loomharness" / "checkpoint.json").is_file()):
            resume = "Read the saved stage with history.py checkpoint before repeating verified work."
            hint = f"{hint}\n{resume}" if hint else resume
        return context(name, hint) if hint else None
    if name == "Stop" and not event.get("stop_hook_active"):
        if event.get("client") in {"codex", "claude", "gemini"} and not (root / "AGENT_STOP").exists():
            hints = []
            if refresh_needed(root, session):
                hint = session_hint(db, root, session, source=name, only_if_new=True, compact=True)
                if hint:
                    hints.append(hint + " Recheck the active task before finishing.")
            transcript = event.get("transcript_path") if event.get("client") == "codex" else None
            if feedback_needs_review(root, session, turn=event.get("turn_id"), transcript=transcript):
                hints.append("This turn has unchecked user feedback or audit coverage. Read harness.py notes list and "
                             "reconcile it before claiming completion. Report evidence gaps as open.")
            if hints:
                return {"decision": "block", "reason": " ".join(hints)}
        status = selected_git_status(root)
        return {"systemMessage": status} if status.startswith("Git:") else None
    if name != "PreToolUse":
        return None
    if (root / "AGENT_STOP").exists():
        return deny("AGENT_STOP: stop work and report status in chat.")
    tool = event.get("tool_name")
    if tool in GATE_TOOLS:
        targets = patch_targets(cwd, event.get("tool_input", {}))
        if targets:
            with workflow_store(root, read_only=True) as state:
                if state is not None and (hold := hk.load("decision")["blocking_hold"](state, root, targets)):
                    return deny(f"Decision {hold} is waiting for the user's choice. Continue only independent work.")
        protected = configured_state_files(root) if targets else set()
        touches_state = any(p.name.lower() in STATE_FILES or (protected and p.resolve() in protected)
                            for p in targets)
        if touches_state and not fresh_evidence(root, event.get("session_id"), protected):
            return deny("Before editing state, open the evidence with harness.py read in this chat.")
    if tool in GATE_TOOLS | SHELL_TOOLS and refresh_needed(root, session):
        if tool in GATE_TOOLS or event.get("client") != "opencode":
            hint = session_hint(db, root, session, source=name, only_if_new=True, compact=True)
            if hint:
                if tool in GATE_TOOLS:
                    return deny(hint + " Recheck the pending edit before retrying.")
                return context(name, hint)
    return None


_NEEDS_DB = object()


def cheap_hook_result(event):
    # Most PreToolUse events are unrelated to state files. Without an
    # AGENT_STOP in cwd or its parents, the full handler returns None for these
    # events regardless of project choice. Avoid opening the database on this
    # frequent path.
    if event.get("hook_event_name") != "PreToolUse":
        return _NEEDS_DB
    if event.get("tool_name") in GATE_TOOLS:
        return _NEEDS_DB
    try:
        cwd = Path(event.get("cwd") or ".").resolve()
    except (OSError, ValueError):
        return _NEEDS_DB
    if (cwd / "AGENT_STOP").exists() or any((p / "AGENT_STOP").exists() for p in cwd.parents):
        return _NEEDS_DB
    if event.get("tool_name") in SHELL_TOOLS and event.get("session_id") and event.get("client") != "opencode":
        with read_preferences() as db:
            root, enabled = project_choice(db, cwd)
            if enabled and refresh_needed(root, event["session_id"]):
                return _NEEDS_DB
    return None


def record_callback(db, event, result, cli):
    cwd = os.path.normcase(str(Path(event["cwd"]).resolve()))
    session = event["session_id"]
    now = time.time()
    version = hk.version()
    specific = (result or {}).get("hookSpecificOutput", {})
    message = specific.get("additionalContext") or specific.get("permissionDecisionReason") or (result or {}).get("reason", "")
    message = message.removeprefix("Project hooks enabled. Briefly confirm in the user's language and continue their task. ")
    workflow = message.startswith(workflow_prefix(version))
    db.execute("PRAGMA busy_timeout=0")
    db.execute("BEGIN IMMEDIATE")
    db.execute("""CREATE TABLE IF NOT EXISTS hook_events (
        cwd TEXT, session TEXT, event TEXT, client TEXT, at REAL,
        PRIMARY KEY(cwd, session)) WITHOUT ROWID""")
    # Keep the older callback table writable by earlier installations during a rollback.
    db.execute("""CREATE TABLE IF NOT EXISTS hook_versions (
        cwd TEXT, session TEXT, at REAL, version TEXT, workflow_version TEXT, workflow_at REAL,
        PRIMARY KEY(cwd, session)) WITHOUT ROWID""")
    db.execute("INSERT OR REPLACE INTO hook_events VALUES(?,?,?,?,?)",
               (cwd, session, event["hook_event_name"], cli, now))
    db.execute("""INSERT INTO hook_versions VALUES(?,?,?,?,?,?)
        ON CONFLICT(cwd, session) DO UPDATE SET at=excluded.at, version=excluded.version,
        workflow_version=coalesce(excluded.workflow_version,hook_versions.workflow_version),
        workflow_at=coalesce(excluded.workflow_at,hook_versions.workflow_at)""",
        (cwd, session, now, version, version if workflow else None, now if workflow else None))


def run_hook(cli):
    # Normalize the client event, filter irrelevant calls, process the
    # canonical event and emit a client-specific decision.
    adapters = hk.load("cli_adapters")
    raw = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    event, cli = adapters["normalize"](raw, cli)
    quick = cheap_hook_result(event)
    if quick is not _NEEDS_DB:
        return
    with closing(open_preferences()) as db:
        with db:
            result = on_event(db, event)
        adapters["emit"](result, cli)
        if event.get("session_id") and event["hook_event_name"] in {"SessionStart", "UserPromptSubmit", "PreToolUse", "Stop"}:
            # Record only callbacks handled above. Ordinary PreToolUse keeps its DB-free path.
            try:
                with db:
                    record_callback(db, event, result, cli)
            except sqlite3.Error:
                pass  # A diagnostic receipt must not change a hook decision.


def loom_hook(hook):
    return (hook.get("statusMessage") or "").startswith(("LoomHarness · ", "Харнесс"))


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def installed_hook_file():
    path = codex_home() / "hooks.json"
    try:
        groups = json.loads(path.read_text(encoding="utf-8-sig"))["hooks"]
        events = [name for name, entries in groups.items()
                  if any(loom_hook(hook) for entry in entries for hook in entry.get("hooks", []))]
        return {"path": str(path), "status": "read", "events": events}
    except FileNotFoundError:
        return {"path": str(path), "status": "missing"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        return {"path": str(path), "status": "unavailable", "reason": str(error)}


def installed_codex_handler(hook):
    if (not loom_hook(hook) or hook.get("source") != "user" or hook.get("isManaged")
            or hook.get("handlerType") != "command" or not hook.get("key")
            or Path(hook.get("sourcePath") or "").resolve() != (codex_home() / "hooks.json").resolve()):
        return False
    helper = (Path.home() / ".agents/skills/loomharness/scripts/harness.py").as_posix()
    command = hook.get("command") or ""
    encoded = "powershell.exe -NoProfile -NonInteractive -EncodedCommand "
    try:
        if os.name == "nt" and command.startswith(encoded):
            decoded = base64.b64decode(command[len(encoded):], validate=True).decode("utf-16-le")
            suffix = " -I -X utf8 '" + helper.replace("'", "''") + "' hook; exit $LASTEXITCODE"
            return re.fullmatch(r"& '(?:[^']|'')+'" + re.escape(suffix), decoded) is not None
        argv = shlex.split(command)
        if argv[1:] != ["-I", "-X", "utf8", helper, "hook"] or not Path(argv[0]).is_absolute():
            return False
        expected = f'"{argv[0]}" -I -X utf8 "{helper}" hook' if os.name == "nt" else shlex.join(argv)
        return command == expected
    except ValueError:
        return False


def hook_registry(cwd, executable, *, installed_only=False):
    try:
        request = hk.load("context")["codex_request"]
        reply = request(cwd, "hooks/list", {"cwds": [str(cwd)]}, executable=executable)
        group = next((g for g in reply["data"] if Path(g["cwd"]) == cwd), None)
        if group is None:
            raise ValueError("Codex omitted the requested project directory")
        fields = ("eventName", "enabled", "trustStatus", "source")
        if installed_only:
            fields += ("key", "statusMessage")
        match = installed_codex_handler if installed_only else loom_hook
        hooks = [{key: hook.get(key) for key in fields} for hook in group["hooks"] if match(hook)]
        return {"status": "queried", "hooks": hooks, "warnings": group.get("warnings", []),
                "errors": group.get("errors", [])}
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        return {"status": "unavailable", "reason": str(error)}


def observed_project(cwd, session=None):
    from datetime import datetime, timezone

    root, enabled = project_choice(None, cwd)
    last = None
    with read_preferences() as db:
        if db is not None:
            root, enabled = project_choice(db, cwd)
            if session and db.execute("SELECT 1 FROM sqlite_master WHERE name='hook_events'").fetchone():
                row = db.execute("SELECT event,client,at FROM hook_events WHERE cwd=? AND session=?",
                                 (os.path.normcase(str(cwd)), session)).fetchone()
                if row:
                    last = {"event": row[0], "client": row[1],
                            "at": datetime.fromtimestamp(row[2], timezone.utc).isoformat()}
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='hook_versions'").fetchone():
                        receipt = db.execute("""SELECT at,version,workflow_version,workflow_at FROM hook_versions
                            WHERE cwd=? AND session=?""", (os.path.normcase(str(cwd)), session)).fetchone()
                        if receipt and receipt[0] == row[2]:
                            last["version"] = receipt[1]
                        if receipt and receipt[2]:
                            last["workflowVersion"] = receipt[2]
                            last["workflowAt"] = datetime.fromtimestamp(receipt[3], timezone.utc).isoformat()
    return root, enabled, last


def doctor(executable, *, recorded_only=False):
    import socket
    from datetime import datetime, timezone

    cwd = Path.cwd().resolve()
    session = os.environ.get("CODEX_THREAD_ID")
    root, enabled, last = observed_project(cwd, session)
    latest = None
    if delivery := delivered_workflow(root, session):
        latest = dict(version=delivery[0], source=delivery[1],
                      at=datetime.fromtimestamp(delivery[2], timezone.utc).isoformat())
    registry = {"status": "not_queried"} if recorded_only else hook_registry(cwd, executable)
    print(json.dumps({"host": socket.gethostname(), "transport": "ssh" if os.environ.get("SSH_CONNECTION") else "local",
                      "cwd": str(cwd), "project": str(root), "session": session, "projectEnabled": enabled,
                      "runtimeVersion": hk.version(),
                      "installedHookVersion": hk.version(Path.home() / ".agents/skills/loomharness"),
                      "teamBoard": board_settings(root)[0],
                      "userHookFile": installed_hook_file(), "codexRegistry": registry,
                      "lastHook": last, "workflowDelivery": latest}, ensure_ascii=False))


def codex_activation(cwd, executable, *, activate=False):
    registry = hook_registry(cwd, executable, installed_only=True)
    enable_error = None
    if activate and registry["status"] == "queried" and not registry["errors"]:
        states = {hook["key"]: {"enabled": True} for hook in registry["hooks"]
                  if hook["enabled"] is False
                  and (hook["eventName"] or "").casefold() in {name.casefold() for name in CODEX_EVENTS}}
        if states:
            request = hk.load("context")["codex_request"]
            try:
                # Match the Codex hook manager's partial update. Trust is a separate field.
                request(cwd, "config/batchWrite", {
                    "edits": [{"keyPath": "hooks.state", "value": states, "mergeStrategy": "upsert"}],
                    "reloadUserConfig": True,
                }, executable=executable)
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                enable_error = str(error)
            registry = hook_registry(cwd, executable, installed_only=True)
    if registry["status"] != "queried":
        return {"state": "unverified", "reason": registry["reason"], "enableError": enable_error,
                "nextStep": "Check the LoomHarness handlers in Codex or rerun setup with --codex PATH."}

    per_event = {name: [hook for hook in registry["hooks"] if hook["source"] == "user"
                        and (hook["eventName"] or "").casefold() == name.casefold()]
                 for name in CODEX_EVENTS}
    missing = [name for name, handlers in per_event.items() if not handlers]
    disabled = [name for name, handlers in per_event.items() if any(h["enabled"] is not True for h in handlers)]
    review = [name for name, handlers in per_event.items()
              if any(h["trustStatus"] not in ("trusted", "managed") for h in handlers)]
    review_labels = [h["statusMessage"] for name in review for h in per_event[name]
                     if h["trustStatus"] not in ("trusted", "managed")]
    next_step = None
    if missing and len(missing) == len(CODEX_EVENTS):
        try:
            with (codex_home() / "config.toml").open("rb") as file:
                feature_disabled = tomllib.load(file).get("features", {}).get("hooks") is False
        except (OSError, ValueError, AttributeError):
            feature_disabled = False
        if feature_disabled:
            next_step = "Codex has hooks disabled in its user configuration ([features] hooks = false). " \
                        "Enabling this setting would affect the entire Codex profile. Ask separately before changing it."
    if next_step is None and (missing or disabled or review or registry["errors"]):
        next_step = ("Review these LoomHarness handlers in Codex. Enable disabled handlers and approve "
                     "new or changed definitions there. In the terminal CLI, use /hooks. "
                     "If handlers are missing, check that hooks are enabled and reload the client configuration.")
    trust_review = ({"handlers": review_labels,
                     "desktop": "Open Codex Settings → Hooks. Open the listed LoomHarness entries and choose the trust action when offered.",
                     "terminal": "In the same Codex profile, open the project in the terminal CLI. Run /hooks, select the listed LoomHarness entries, and confirm trust."}
                    if review_labels else None)
    return {"state": "action_required" if next_step else "ready", "missingEvents": missing,
            "disabledEvents": disabled, "reviewEvents": review, "trustReview": trust_review,
            "errors": registry["errors"], "enableError": enable_error, "nextStep": next_step}


def setup(cli, executable, *, activate=False):
    cwd = Path.cwd().resolve()
    root, enabled, _ = observed_project(cwd)
    if activate and enabled is not True:
        with closing(open_preferences()) as db, db:
            save_choice(db, root, True)
        enabled = True
    activation = codex_activation(cwd, executable, activate=activate) if cli == "codex" else {
        "state": "unverified", "nextStep": f"Verify hook activation and any required approval in {cli}."}
    question = None
    if not activate and (enabled is not True or activation["state"] != "ready"):
        question = {"header": "LoomHarness", "question": QUESTION,
                    "options": [ENABLE_LABEL, "Leave as is" if enabled is True else DISABLE_LABEL]}
    argv = [sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve())]
    enable_argv = argv + ["setup", "--cli", cli, "--activate"] if question else None
    if enable_argv and executable:
        enable_argv += ["--codex", executable]
    print(json.dumps({"client": cli, "project": str(root), "cwd": str(cwd), "projectEnabled": enabled,
                      "hookActivation": activation, "question": question,
                      "enableArgv": enable_argv, "skillPath": str(Path(__file__).resolve().parents[1] / "SKILL.md"),
                      "declineArgv": argv + ["disable"] if enabled is None else None}, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("enable", "disable", "status"):
        commands.add_parser(name)
    decision = hk.load("decision")
    decision["arguments"](commands)
    feedback = hk.load("feedback")
    feedback["arguments"](commands)
    diagnose = commands.add_parser("doctor", help="inspect project choice, Codex registry and latest observed callback")
    diagnose.add_argument("--codex", help="Codex executable used by the host application")
    diagnose.add_argument("--recorded-only", action="store_true",
                          help="read declared hooks and the last callback without starting Codex")
    activation = commands.add_parser("setup", help="show the project's hook activation question and next steps")
    activation.add_argument("--cli", default="codex", choices=SETUP_CLIENTS)
    activation.add_argument("--codex", help="Codex executable used by the host application")
    activation.add_argument("--activate", action="store_true", help="Apply activation after the user approves")
    hook = commands.add_parser("hook")
    hook.add_argument("--cli", choices=("auto", "portable", "codex", "claude", "gemini", "antigravity", "opencode", "dsh"),
                      default="auto",
                      help="Target CLI event and decision format (default auto)")
    hk.load("self_update")["add_parser"](commands)
    read = commands.add_parser("read")
    read.add_argument("path")
    read.add_argument("--start", type=int, default=1)
    read.add_argument("--lines", type=int, help="Maximum lines (default 40, or 12 when searching).")
    read.add_argument("--find", help="Literal text to find from --start.")
    args = parser.parse_args()
    if args.command == "update":
        sys.exit(hk.load("self_update")["main"](args))
    if args.command == "hook":
        run_hook(args.cli)
        return
    if args.command == "doctor":
        doctor(args.codex, recorded_only=args.recorded_only)
        return
    if args.command == "setup":
        setup(args.cli, args.codex, activate=args.activate)
        return
    if args.command == "decision":
        with read_preferences() as db:
            root, enabled = project_choice(db, Path.cwd().resolve(), reading_from_subdir=True)
        reading = args.action == "status"
        if not enabled and not reading:
            raise ValueError("Enable LoomHarness for this project before recording a decision.")
        with workflow_store(root, read_only=reading) as state, (state if state is not None else nullcontext()):
            result = decision["handle"](state, root, args)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return
    if args.command == "notes":
        with read_preferences() as db:
            root, enabled = project_choice(db, Path.cwd().resolve(), reading_from_subdir=True)
        if not enabled:
            raise ValueError("Enable LoomHarness for this project before tracking feedback.")
        with workflow_store(root) as state, state:
            result = feedback["run"](state, args, root)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        if args.action == "check" and result["state"] != "ready":
            sys.exit(1)
        return
    if args.command in {"status", "read"}:
        with read_preferences() as db:
            dispatch(db, args)
        return
    with closing(open_preferences()) as db, db:
        dispatch(db, args)


def dispatch(db, args):
    if args.command == "hook":
        run_hook(getattr(args, "cli", "auto"))
        return
    cwd = Path.cwd().resolve()
    root, enabled = project_choice(db, cwd, reading_from_subdir=args.command == "read")
    if args.command in {"enable", "disable"}:
        enabled = args.command == "enable"
        save_choice(db, root, enabled)
        print(choice_message(enabled), root)
        return
    if args.command == "status":
        print("Project choice:", "pending." if enabled is None else choice_message(enabled), root)
        print("Hook registration and events for this chat: harness.py doctor")
        if enabled and (root / "AGENT_STOP").exists():
            print("AGENT_STOP has paused activity.")
        _, policy = board_settings(root)
        print("Git disabled for this project." if policy and policy[0] == "none" else git_status(Path(policy[1]) if policy else root))
    elif enabled:
        read_evidence(root, args)
    else:
        raise ValueError("Enable project hooks before recording an evidence read.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        sys.exit(str(error))
