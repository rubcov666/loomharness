"""Start and observe local commands without asking a model to poll a process."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
SCHEMA = """CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, signature TEXT NOT NULL, revision TEXT,
    state TEXT NOT NULL, created REAL NOT NULL, started REAL, updated REAL NOT NULL,
    finished REAL, exit_code INTEGER, error TEXT
) WITHOUT ROWID"""
RUN_ID = re.compile(r"[a-z0-9][a-z0-9_.-]{0,62}\Z")
ACTIVE = {"starting", "running"}
HEARTBEAT = 10
STALE_AFTER = 45


def project_logs(project):
    project = Path(project).resolve(strict=True)
    logs = (project / ".loomharness" / "logs").resolve()
    if not project.is_dir() or not logs.is_relative_to(project):
        raise ValueError("Expected a project with a local .loomharness/logs directory.")
    return logs


def run_id(value):
    if not isinstance(value, str) or not RUN_ID.fullmatch(value):
        raise ValueError("Use a run ID with lowercase letters, numbers, dots, underscores or hyphens.")
    return value


def command(argv):
    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and "\0" not in x for x in argv) or not argv[0]:
        raise ValueError("Expected a program and its arguments as a list of strings.")
    return argv


def seconds(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Expected a finite nonnegative number of seconds.")
    return value


def db_path(project):
    return project_logs(project) / "runs.sqlite3"


def run_log(database, key):
    return database.parent / ("run-" + key + ".log")


def writer(database):
    db = sqlite3.connect(database, timeout=5)
    db.row_factory = sqlite3.Row
    return db


def change(database, key, expected, **values):
    with closing(writer(database)) as db, db:
        fields = ",".join(f"{key}=?" for key in values)
        return db.execute(f"UPDATE jobs SET {fields} WHERE id=? AND state=?",
                          (*values.values(), key, expected)).rowcount == 1


def snapshot(db, database, key):
    row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
    if row is None:
        raise ValueError("Unknown run ID in this project.")
    now = time.time()
    state = row["state"]
    if state in ACTIVE and now - row["updated"] > STALE_AFTER:
        state = "unknown"
    result = {"run_id": key, "state": state, "log": str(run_log(database, key)),
              "elapsed_seconds": round(max(0, (row["finished"] or now) - (row["started"] or row["created"])), 2)}
    for field in ("revision", "exit_code", "error"):
        if row[field] is not None:
            result[field] = row[field]
    return result


def watch(project, key, *, wait=None):
    key = run_id(key)
    database = db_path(project)
    if not database.is_file():
        raise ValueError("No background runs in this project.")
    deadline = None if wait is None else time.monotonic() + seconds(wait)
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        while True:
            result = snapshot(db, database, key)
            if deadline is None or result["state"] not in ACTIVE:
                return result
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return dict(result, wait_timed_out=True)
            time.sleep(min(0.25, remaining))


def execute(argv, cwd, log, *, timeout=None, heartbeat=None):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    try:
        with os.fdopen(os.open(log, flags, 0o600), "wb") as stream:
            with subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stream,
                                  stderr=subprocess.STDOUT) as child:
                deadline = time.monotonic() + timeout if timeout is not None else None
                while True:
                    delay = max(0, min(HEARTBEAT, deadline - time.monotonic())) if deadline is not None else HEARTBEAT
                    try:
                        code = child.wait(timeout=delay if deadline is not None or heartbeat else None)
                        return {"state": "passed" if code == 0 else "failed",
                                "exit_code": code if code >= 0 else 128 - code}
                    except subprocess.TimeoutExpired:
                        if deadline is not None and time.monotonic() >= deadline:
                            child.kill()
                            child.wait()
                            return {"state": "timed_out", "exit_code": 124}
                        if heartbeat:
                            heartbeat()
    except OSError as exc:
        # Keep the error category and preserve captured bytes, without printing argv.
        return {"state": "launch_failed", "exit_code": 1, "error": exc.strerror or type(exc).__name__}


def attach_failure(log, result):
    if result["state"] == "failed":
        import context

        if diagnostic := context.first_diagnostic(log):
            result["error"] = diagnostic


def worker(project, key):
    argv, timeout = json.load(sys.stdin)
    database = db_path(project)
    key = run_id(key)
    started = time.time()
    if not change(database, key, "starting", state="running", started=started, updated=started):
        return
    log = run_log(database, key)
    result = execute(command(argv), project, log, timeout=timeout,
                     heartbeat=lambda: change(database, key, "running", updated=time.time()))
    attach_failure(log, result)
    now = time.time()
    change(database, key, "running", **result, finished=now, updated=now)


def start(project, argv, *, key=None, revision=None, timeout=None, guard=None):
    project = Path(project).resolve(strict=True)
    argv = command(argv)
    key = uuid4().hex[:16] if key is None else run_id(key)
    timeout = None if timeout is None else seconds(timeout)
    request = [argv, revision, timeout]
    if guard is not None:
        request.append({"resources": [guard[0], str(guard[1]) if guard[1] else None]})
    signature = hashlib.sha256(json.dumps(request).encode("utf-8")).hexdigest()
    database = db_path(project)
    database.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    now = time.time()
    with closing(writer(database)) as db, db:
        db.execute(SCHEMA)
        inserted = db.execute("""INSERT OR IGNORE INTO jobs(id,signature,revision,state,created,updated)
            VALUES(?,?,?,'starting',?,?)""", (key, signature, revision, now, now)).rowcount
        if not inserted:
            previous = db.execute("SELECT signature,state FROM jobs WHERE id=?", (key,)).fetchone()
            if previous[0] != signature:
                raise ValueError("This run ID already identifies a different command, revision, timeout or resource scope.")
            if previous["state"] == "deferred":
                inserted = db.execute("""UPDATE jobs SET state='starting',created=?,updated=?,finished=NULL,
                    exit_code=NULL,error=NULL WHERE id=? AND state='deferred'""", (now, now, key)).rowcount
    if inserted and guard is not None:
        import resources

        try:
            pressure = resources.policy(project, windows_host=guard[0], ssh_config=guard[1])
            permitted = resources.limit(pressure, 2)
        except (ValueError, OSError) as exc:
            ended = time.time()
            change(database, key, "starting", state="launch_failed", exit_code=1, error=str(exc),
                   finished=ended, updated=ended)
            return watch(project, key)
        competing = False
        if permitted == 1:
            with closing(writer(database)) as db:
                competing = db.execute("""SELECT 1 FROM jobs WHERE id<>? AND updated>=? AND
                    (state='running' OR (state='starting' AND (created<? OR (created=? AND id<?)))) LIMIT 1""",
                    (key, time.time() - STALE_AFTER, now, now, key)).fetchone() is not None
        if permitted == 0 or competing:
            ended = time.time()
            change(database, key, "starting", state="deferred", exit_code=75,
                   error="; ".join([pressure["level"], *pressure["reasons"]]), finished=ended, updated=ended)
            return watch(project, key)
    if inserted:
        options = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
                   if os.name == "nt" else {"start_new_session": True})
        try:
            child = subprocess.Popen(
                [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve()), str(project), key],
                cwd=project, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                encoding="utf-8", **options)
            with child.stdin as stream:
                json.dump([argv, timeout], stream)
        except OSError as exc:
            ended = time.time()
            change(database, key, "starting", state="launch_failed", exit_code=1,
                   error=exc.strerror or type(exc).__name__, finished=ended, updated=ended)
    return watch(project, key)


def batch(project, manifest, jobs, *, guard=None):
    project = Path(project).resolve(strict=True)
    with Path(manifest).open(encoding="utf-8-sig") as stream:
        entries = json.load(stream)
    if not isinstance(entries, list) or not 1 <= len(entries) <= 64 or not 1 <= jobs <= len(entries):
        raise ValueError("Supply 1–64 checks and no more parallel jobs than checks.")
    names = set()
    for entry in entries:
        if (not isinstance(entry, dict) or not {"name", "argv"} <= set(entry) <= {"name", "argv", "output"}
                or type(entry.get("output", False)) is not bool):
            raise ValueError("Each check needs a name and argv, with optional output (true or false).")
        name = run_id(entry["name"])
        if name in names:
            raise ValueError("Use unique check names.")
        names.add(name)
        command(entry["argv"])
    logs = project_logs(project)
    logs.mkdir(parents=True, exist_ok=True, mode=0o700)
    directory = Path(tempfile.mkdtemp(prefix="batch.", dir=logs))

    def check(entry):
        log = directory / ("check-" + entry["name"] + ".log")
        started = time.monotonic()
        result = execute(entry["argv"], project, log)
        attach_failure(log, result)
        if entry.get("output") and log.is_file():
            with log.open("rb") as stream:
                raw = stream.read(1025)
            result["output"] = raw[:1024].decode("utf-8-sig", "replace").rstrip()
            if len(raw) > 1024:
                result["output_truncated"] = True
        return dict(result, name=entry["name"], log=str(log), elapsed_seconds=round(time.monotonic() - started, 2))

    if guard is None:
        return list(map(check, entries))
    import resources

    # Submit only work that fits the current capacity. Already running checks keep their logs.
    results = [None] * len(entries)
    following = 0
    active = {}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        while following < len(entries) or active:
            if following < len(entries):
                pressure = resources.policy(project, windows_host=guard[0], ssh_config=guard[1])
                permitted = resources.limit(pressure, jobs)
                while following < len(entries) and len(active) < permitted:
                    active[pool.submit(check, entries[following])] = following
                    following += 1
                if not active and not permitted:
                    for index in range(following, len(entries)):
                        results[index] = {"name": entries[index]["name"], "state": "deferred",
                                          "exit_code": 75, "resources": pressure}
                    break
            if active:
                done, _ = wait(active, return_when=FIRST_COMPLETED)
                for future in done:
                    results[active.pop(future)] = future.result()
    return results


def run(project, args):
    guard = None
    if args.action in {"start", "batch"}:
        if args.ssh_config and not args.windows_host:
            raise ValueError("--ssh-config requires --windows-host")
        if args.heavy or args.windows_host is not None or (args.action == "batch" and args.jobs > 1):
            guard = (args.windows_host, args.ssh_config)
    if args.action == "start":
        if args.argv[:1] != ["--"]:
            raise ValueError("Pass a program and its arguments after --.")
        result = start(project, args.argv[1:], key=args.run_id, revision=args.revision, timeout=args.timeout, guard=guard)
        code = {"launch_failed": 1, "deferred": 75}.get(result["state"], 0)
    elif args.action == "batch":
        result = batch(project, args.manifest, args.jobs, guard=guard)
        code = next((item["exit_code"] for item in result if item["exit_code"]), 0)
    else:
        wait = args.seconds if args.action == "wait" else None
        result = watch(project, args.run_id, wait=wait)
        code = (result.get("exit_code", 2 if result["state"] == "unknown" else 124)
                if wait is not None else 0)
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return code


if __name__ == "__main__":
    worker(sys.argv[1], sys.argv[2])
