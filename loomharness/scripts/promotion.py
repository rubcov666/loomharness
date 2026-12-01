"""Reconcile staged changes with a production candidate and the running deployment."""

import re
from pathlib import Path

from build_check import object_from
from evidence import Evidence


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def revision(value):
    require(isinstance(value, str) and re.fullmatch(r"(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})", value),
            "Use a full Git commit ID or SHA-256.")
    return value.lower()


def verify_stage(plan, proof):
    for item in plan["include"].values():
        proof.verify(item["evidence"])
    if runtime := plan.get("runtime_revision"):
        proof.verify(plan["runtime_evidence"], markers=(plan["revision"], runtime))


def read_plan(path, *, proof=None):
    plan = object_from(path)
    if proof is None:
        proof = Evidence(Path.cwd(), exclude=(path,))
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
        require(isinstance(result, dict) and result.get("status") == "passed" and result.get("evidence"),
                f"Included change {name} needs passing evidence on the tested candidate.")
        require(revision(result.get("revision")) == candidate, f"Included change {name} was tested on a different revision.")
    require(all(text(reason) for reason in defer.values()), "Each deferred change needs a reason.")
    result = {"target": plan["target"], "revision": candidate, "include": include, "defer": defer,
              "verify_deferred": True}
    runtime = revision(plan["runtime_revision"]) if "runtime_revision" in plan else candidate
    if runtime != candidate:
        require(plan.get("runtime_evidence"), "Reference the staged candidate-to-runtime mapping in runtime_evidence.")
        result.update(runtime_revision=runtime, runtime_evidence=plan["runtime_evidence"])
    verify_stage(result, proof)
    return result


def verify_live(plan, path, *, proof=None):
    live = object_from(path)
    if proof is None:
        proof = Evidence(Path.cwd(), exclude=(path,))
    require(live.get("target") == plan["target"], "Live evidence is for a different target.")
    observed = revision(live.get("revision"))
    expected = plan.get("runtime_revision", plan["revision"])
    require(observed == expected,
            f"Running revision differs from the tested candidate. Expected {expected}, observed {observed}.")
    verify_stage(plan, proof)
    checks = live.get("checks")
    require(isinstance(checks, dict), "Provide live checks for the staged changes.")
    verified = {}
    deferred = {}
    issues = []
    if not live.get("revision_evidence"):
        issues.append("Reference the observation of the running revision in revision_evidence.")
    else:
        proof.verify(live["revision_evidence"], markers=(observed,))
    for name in plan["include"]:
        item = checks.get(name)
        if isinstance(item, dict) and item.get("status") == "passed" and item.get("evidence"):
            proof.verify(item["evidence"])
            verified[name] = item["evidence"]
        else:
            issues.append(f"Missing passing live evidence for {name}.")
    for name in plan["defer"]:
        item = checks.get(name)
        if isinstance(item, dict) and item.get("status") in ("absent", "unchanged") and item.get("evidence"):
            proof.verify(item["evidence"])
            deferred[name] = {"status": item["status"], "evidence": item["evidence"]}
        elif isinstance(item, dict) and item.get("status") in ("present", "passed"):
            issues.append(f"Deferred change found in production: {name}.")
        else:
            issues.append(f"Missing evidence that deferred change {name} is absent or unchanged.")
    require(not issues, " ".join(issues))
    result = {"target": plan["target"], "revision": observed, "verified": verified, "deferred": deferred}
    if observed != plan["revision"]:
        result["candidate_revision"] = plan["revision"]
    result["revision_evidence"] = live["revision_evidence"]
    return result


def check(plan_path, live_path=None, *, root=None):
    proof = Evidence(root or Path.cwd(), exclude=[path for path in (plan_path, live_path) if path is not None])
    plan = read_plan(plan_path, proof=proof)
    result = {"status": "ready", "target": plan["target"], "revision": plan["revision"],
              "include": list(plan["include"]), "defer": plan["defer"]}
    if "runtime_revision" in plan:
        result["runtime_revision"] = plan["runtime_revision"]
    if live_path is not None:
        result.update(status="verified", **verify_live(plan, live_path, proof=proof))
    return result
