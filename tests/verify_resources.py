"""Offline checks for shared resource snapshots and pressure-aware operation admission."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "loomharness" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import resource_sources
import resources

NORMAL = {"cpu_percent": 20, "memory_available_percent": 65, "disk_busy_percent": 10,
          "disk_read_bps": 8000, "disk_write_bps": 9000}
CRITICAL = dict(NORMAL, memory_available_percent=0.1, commit_percent=99, disk_busy_percent=100)


def cache_sample(profile, sample, *, host=None):
    key = hashlib.sha256(json.dumps([host, None]).encode()).hexdigest()
    directory = profile / "loomharness" / "resource-cache"
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / (key + ".sqlite3"))) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS snapshot(id INTEGER PRIMARY KEY, expires REAL, value TEXT)")
        db.execute("INSERT OR REPLACE INTO snapshot VALUES (1,?,?)", (time.time()+240, json.dumps(sample)))


def invoke(root, env, script, *args, exit_code=0):
    proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(SCRIPTS / script), *args],
                          cwd=root, env=env, encoding="utf-8", capture_output=True, timeout=15)
    assert proc.returncode == exit_code, (proc.args, proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def verify_probe(profile):
    assert set(resources.classify(CRITICAL)[1]) == {"memory", "memory_commit", "disk_busy"}
    assert resources.classify({"cpu_percent": 86}) == ("elevated", ["cpu"])
    assert resources.classify({}, strict=True)[0] == "unavailable"
    assert resources.limit({"level": "critical"}, 3) == 0
    assert resources.limit({"level": "elevated"}, 3) == 1
    assert resources.normalize({"disk_busy_percent": 689, "cpu_percent": float("nan")}) == {"disk_busy_percent": 100}

    with patch.object(resource_sources.subprocess, "run") as call:
        call.return_value = subprocess.CompletedProcess("ssh", 0, json.dumps(NORMAL).encode(), b"")
        assert resource_sources.windows("fixture") == NORMAL
        argv = call.call_args.args[0]
        script = base64.b64decode(argv[-1]).decode("utf-16-le")
        assert argv[:2] == ["ssh", "-T"] and "StrictHostKeyChecking=yes" in argv and "--" in argv
        assert "-NoProfile" in argv and "-NonInteractive" in argv
        assert ".WaitOne(8000)" in script and "[Environment]::Exit(124)" in script
        assert "GZipStream" not in script and "Get-Process" not in script
        assert call.call_args.kwargs["timeout"] > 8

    with patch.dict(os.environ, {"CODEX_HOME": str(profile)}):
        with patch.object(resource_sources, "windows", return_value={"error": "probe_timed_out"}) as sampler:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(resources.observed, ["cached-windows", "cached-windows"]))
            assert results == [{"error": "probe_timed_out"}]*2 and sampler.call_count == 1


def verify_commands(root, profile, env):
    cache_sample(profile, CRITICAL)
    report = invoke(root, env, "context.py", "resources")
    assert report["level"] == "critical" and report["metrics"]["local"]["disk_write_bps"] == 9000
    command = [sys.executable, "-c", "from pathlib import Path; Path('launched').touch()"]
    start = ("start", "--heavy", "--id", "release-fixture", "--", *command)
    held = invoke(root, env, "context.py", *start, exit_code=75)
    assert held["state"] == "deferred" and held["run_id"] == "release-fixture" and not (root/"launched").exists()

    manifest = root / "checks.json"
    manifest.write_text(json.dumps([{"name":"first", "argv":command}, {"name":"second", "argv":command}]), encoding="utf-8")
    batch = invoke(root, env, "context.py", "batch", str(manifest), "--jobs", "2", exit_code=75)
    assert all(r["state"] == "deferred" for r in batch) and not (root/"launched").exists()

    cache_sample(profile, dict(NORMAL, cpu_percent=91))
    exclusive = ("from pathlib import Path; import time; p=Path('active-check'); "
                 "f=p.open('x'); f.close(); time.sleep(.2); p.unlink()")
    checks = [{"name": label, "argv": [sys.executable, "-c", exclusive]} for label in ("first", "second")]
    manifest.write_text(json.dumps(checks), encoding="utf-8")
    batch = invoke(root, env, "context.py", "batch", str(manifest), "--jobs", "2")
    assert all(r["state"] == "passed" for r in batch)

    cache_sample(profile, NORMAL)
    assert invoke(root, env, "context.py", *start)["run_id"] == "release-fixture"
    assert invoke(root, env, "context.py", "wait", "release-fixture", "--seconds", "8")["state"] == "passed"
    assert (root/"launched").exists()


def verify_coordinator(root, profile, env):
    helper = [sys.executable, "-I", "-B", str(SCRIPTS / "harness.py"), "enable"]
    subprocess.run(helper, cwd=root, env=env, check=True, capture_output=True, timeout=8)
    invoke(root, env, "team.py", "native", "init", "--goal", "verify controlled work",
           "--slots", "2", "--simple-model", "worker", "--strong-model", "reviewer")
    card = invoke(root, env, "team.py", "native", "add", "--role", "developer", "--title", "check",
                  "--scope", "fixture", "--criterion", "complete", "--hours", "1")
    cache_sample(profile, CRITICAL)
    view = invoke(root, env, "team.py", "native", "status")
    assert view["next"]["action"] == "wait_resources" and view["slots"]["maximum"] == 0
    blocked = invoke(root, env, "team.py", "native", "dispatch", str(card["id"]), "--available", "none")
    assert blocked["operation"] == "defer"
    stock = invoke(root, env, "team.py", "inbox", "--next")
    assert stock["action"] == "wait_resources"
    assert invoke(root, env, "team.py", "dispatch", str(card["id"]))["operation"] == "defer"
    cache_sample(profile, NORMAL)
    assert invoke(root, env, "team.py", "native", "status")["next"]["action"] == "dispatch"
    ready = invoke(root, env, "team.py", "native", "dispatch", str(card["id"]), "--available", "none")
    assert ready["operation"] == "spawn_agent"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        profile, project = Path(folder) / "profile", Path(folder) / "project"
        project.mkdir()
        env = dict(os.environ, CODEX_HOME=str(profile), CODEX_THREAD_ID="fixture-lead")
        verify_probe(profile)
        verify_commands(project, profile, env)
        verify_coordinator(project, profile, env)
    print("PASS: resource classification, shared Windows probe deadline, deferral, serial batches and coordinator")
