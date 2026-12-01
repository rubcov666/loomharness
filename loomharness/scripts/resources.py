"""Shared on-demand resource readings and admission policy."""

from contextlib import closing
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import tempfile
import time

import hk
import resource_sources as sources


FIELDS = (
    "cpu_percent", "memory_available_percent", "memory_available_mib", "commit_percent",
    "disk_read_bps", "disk_write_bps", "disk_busy_percent", "disk_free_percent",
    "page_in_per_s", "page_out_per_s",
)
CACHE_SECONDS = 10
REMOTE_SECONDS = 20
FAILED_REMOTE_SECONDS = 45


def normalize(data):
    clean = {}
    for key in FIELDS:
        value = data.get(key)
        if type(value) not in (int, float) or not math.isfinite(value):
            continue
        if key.endswith("_percent"):
            value = max(0, min(100, value))
        elif value < 0:
            continue
        clean[key] = round(value, 1)
    if error := data.get("error"):
        clean["error"] = error
    return clean


def sample(host=None, config=None):
    return normalize(sources.local() if host is None else sources.windows(host, config))


def observed(host=None, config=None):
    # Cache reads avoid a writer lock. Refreshes serialize by configured host.
    key = hashlib.sha256(json.dumps([host, str(config) if config else None]).encode()).hexdigest()
    home = hk.profile_home()
    namespace = hashlib.sha256(str(home).encode()).hexdigest()[:16]
    directories = (home / "resource-cache", Path(tempfile.gettempdir()) / ("loomharness-resources-" + namespace))
    for directory in directories:
        sampled = None
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            with closing(sqlite3.connect(directory / (key + ".sqlite3"), timeout=1)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS snapshot(id INTEGER PRIMARY KEY, expires REAL, value TEXT)")
                row = db.execute("SELECT expires,value FROM snapshot WHERE id=1").fetchone()
                if row and row[0] > time.time():
                    return json.loads(row[1])
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT expires,value FROM snapshot WHERE id=1").fetchone()
                if row and row[0] > time.time():
                    return json.loads(row[1])
                sampled = sample(host, config)
                lifetime = CACHE_SECONDS if host is None else FAILED_REMOTE_SECONDS if "error" in sampled else REMOTE_SECONDS
                db.execute("INSERT OR REPLACE INTO snapshot VALUES (1,?,?)",
                           (time.time() + lifetime, json.dumps(sampled)))
                return sampled
        except (OSError, sqlite3.Error, ValueError) as error:
            if sampled is not None:
                return sampled
            if isinstance(error, ValueError):
                if not isinstance(error, json.JSONDecodeError):
                    raise
            if (getattr(error, "sqlite_errorcode", 0) & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                return {"error": "probe_busy"}
    return sample() if host is None else {"error": "probe_cache_unavailable"}


def classify(metrics, *, strict=False):
    high = []
    critical = []
    for key, name, warn, stop in (
        ("cpu_percent", "cpu", 85, 95),
        ("commit_percent", "memory_commit", 90, 97),
        ("disk_busy_percent", "disk_busy", 85, 95),
        ("memory_available_percent", "memory", 85, 95),
        ("disk_free_percent", "disk_space", 95, 98),
    ):
        value = metrics.get(key)
        if value is None:
            continue
        if key in {"memory_available_percent", "disk_free_percent"}:
            value = 100 - value
        if value >= stop:
            critical.append(name)
        elif value >= warn:
            high.append(name)
    if critical:
        return "critical", critical
    if strict and ("error" in metrics or not {"cpu_percent", "memory_available_percent"} <= metrics.keys()):
        return "unavailable", ["probe_unavailable"]
    if high:
        return "elevated", high
    return ("normal", []) if any(k in metrics for k in ("cpu_percent", "memory_available_percent", "disk_busy_percent")) else ("unknown", [])


def assess(project, *, windows_host=None, ssh_config=None):
    if ssh_config and not windows_host:
        raise ValueError("--ssh-config requires --windows-host")
    local = dict(observed())
    free = sources.safe(lambda: sources.free_space(project), None)
    if free is not None:
        local["disk_free_percent"] = round(free, 1)
    metrics = {"local": local}
    if windows_host is not None:
        metrics["windows"] = observed(windows_host, ssh_config)
    order = {"unknown": 0, "normal": 1, "elevated": 2, "unavailable": 3, "critical": 4}
    states = [(key, *classify(value, strict=key == "windows")) for key, value in metrics.items()]
    level = max((state for _, state, _ in states), key=order.get)
    reasons = [f"{key}:{reason}" for key, state, names in states if state == level for reason in names]
    return {"level": level, "reasons": reasons, "metrics": metrics}


def policy(project, *, windows_host=None, ssh_config=None):
    result = assess(project, windows_host=windows_host, ssh_config=ssh_config)
    return {key: result[key] for key in ("level", "reasons")}


def limit(policy, slots):
    if policy is None:
        return slots
    if policy["level"] in {"critical", "unavailable"}:
        return 0
    return min(1, slots) if policy["level"] == "elevated" else slots
