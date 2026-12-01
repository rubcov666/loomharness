"""Reconcile staged changes with a production candidate and the running deployment."""

import re

from build_check import object_from


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def revision(value):
    require(isinstance(value, str) and re.fullmatch(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})", value),
            "Use a full Git commit ID or SHA-256.")
    return value.lower()


def read_plan(path):
    plan = object_from(path)
    require({"target", "revision", "staged", "include", "defer"} <= plan.keys() and text(plan.get("target")),
            "The promotion plan needs target, revision, staged, include and defer.")
    candidate = revision(plan["revision"])
    staged, include, defer = (plan[key] for key in ("staged", "include", "defer"))
    require(isinstance(staged, list) and all(text(name) for name in staged) and len(set(staged)) == len(staged),
            "The staging inventory must list distinct change IDs.")
    require(isinstance(include, dict) and include and isinstance(defer, dict),
            "Provide at least one included change and a map of deferred changes.")
    require(not (include.keys() & defer.keys()), "A change cannot be both included and deferred.")
    missing = set(staged) - (include.keys() | defer.keys())
    extra = (include.keys() | defer.keys()) - set(staged)
    require(not missing, "Staged changes need an include or defer decision: " + ", ".join(sorted(missing)))
    require(not extra, "Changes missing from the staging inventory: " + ", ".join(sorted(extra)))
    for name, result in include.items():
        require(isinstance(result, dict) and result.get("status") == "passed" and text(result.get("evidence")),
                f"Included change {name} needs passing evidence on the tested candidate.")
        require(revision(result.get("revision")) == candidate, f"Included change {name} was tested on a different revision.")
    require(all(text(reason) for reason in defer.values()), "Each deferred change needs a reason.")
    return {"target": plan["target"], "revision": candidate, "include": include, "defer": defer}


def verify_live(plan, path):
    live = object_from(path)
    require(live.get("target") == plan["target"], "Live evidence is for a different target.")
    require(revision(live.get("revision")) == plan["revision"], "Running revision differs from the tested candidate.")
    checks = live.get("checks")
    require(isinstance(checks, dict), "Provide live checks for the included changes.")
    verified = {}
    for name in plan["include"]:
        item = checks.get(name)
        require(isinstance(item, dict) and item.get("status") == "passed" and text(item.get("evidence")),
                f"Missing passing live evidence for {name}.")
        verified[name] = item["evidence"]
    return {"target": plan["target"], "revision": plan["revision"], "verified": verified}


def check(plan_path, live_path=None):
    plan = read_plan(plan_path)
    result = {"status": "ready", "target": plan["target"], "revision": plan["revision"],
              "include": list(plan["include"]), "defer": plan["defer"]}
    if live_path is not None:
        result.update(status="verified", **verify_live(plan, live_path))
    return result
