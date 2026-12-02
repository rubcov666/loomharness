"""Offline check for named native roles and the existing board protocol."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory


TEAM = Path(__file__).resolve().parents[1] / "loomharness" / "scripts" / "team.py"


def main():
    with TemporaryDirectory() as scratch:
        project = Path(scratch) / "project"
        project.mkdir()
        env = dict(os.environ, CODEX_HOME=str(Path(scratch) / "profile"))

        def call(*args, actor="lead", error=None, stdin=None, raw=False):
            command = [sys.executable, "-I", "-B", "-X", "utf8", str(TEAM), "native", "--actor", actor]
            result = subprocess.run(command + list(map(str, args)), cwd=project, env=env,
                                    encoding="utf-8", input=stdin, capture_output=True, timeout=15)
            if error:
                assert result.returncode and error in result.stderr, (args, result.stderr)
            else:
                assert result.returncode == 0, (args, result.stderr)
                return result.stdout if raw else json.loads(result.stdout)

        def card(area, role=None):
            options = ["--agent-role", role] if role else []
            return call("add", "--role", area, "--title", area, "--scope", area, "--criterion", "Evidence matches",
                        "--resource", area, "--hours", "0.5", *options)["id"]

        def submit(task, ticket, actor, artifact=None, quick=True):
            claim = call("claim", task, ticket, actor=actor)
            assert claim["scratch"] == f"context.py scratch open {ticket}"
            assert Path(claim["scratch_path"]).is_dir()
            if artifact is None:
                artifact = project / f"report-{task}.txt"
                artifact.write_text(f"Evidence for {task}", encoding="utf-8")
            revision = sha256(artifact.read_bytes()).hexdigest()
            flags = ["--quick-review"] if quick else []
            call("submit", task, ticket, "Checked", "--revision", revision, "--artifact", artifact.name,
                 *flags, actor=actor)
            return revision

        assert call("intake")["next"]["command"] == "team.py native init --goal GOAL --cards -"
        assert "guidance" in call("profession", "tester")
        assert call("profession", "QA")["role"] == "tester"
        assert "research maintained public sources" in call("profession", "localization")["proposal"]
        added_role = project / ".loomharness/professions.json"
        added_role.parent.mkdir()
        added_role.write_text(json.dumps({"localization": "Compare the translated text against source meaning and layout."}),
                              encoding="utf-8")
        assert "source meaning" in call("profession", "localization")["guidance"]
        profile = Path(env["CODEX_HOME"])
        profile.mkdir()
        with closing(sqlite3.connect(profile / "state_1.sqlite")) as db, db:
            db.execute("CREATE TABLE threads(id TEXT PRIMARY KEY, model TEXT, reasoning_effort TEXT)")
            db.execute("INSERT INTO threads VALUES ('lead','example-current','high')")
        call("init", "--goal", "Make the documentation usable", "--slots", 3)
        assert call("intake")["profession"]["role"] == "product_manager"
        assert "profession" not in call("intake")
        call("organize", "-", "--slots", 3, "--git", "none", stdin=json.dumps({
            "navigation": "Own navigation", "style": "Own visual style", "docs": "Own documentation",
        }))
        first = card("navigation", "designer")
        second = card("style", "designer")
        testing = card("docs", "tester")
        prep = "Confirm the acceptance criterion against the plan"
        start = call("status", "--prep", prep)
        assert start["coordinatorRole"] == "product_manager"
        assert start["next"] == {"action": "dispatch", "cards": [{"id": first, "agent_role": "designer"}]}
        call("dispatch", first, "--agent-role", "product_manager", error="coordinator is the product manager")
        call("dispatch", first, "--agent-role", "navigation_feature", error="Offer the user to research")
        call("dispatch", first, "--agent-role", "analyst", error="edit the open card")
        route = call("dispatch", first, "--available", "none")
        assert route["taskName"] == "designer" and route["operation"] == "spawn_agent"
        assert route["model"] == "example-current" and route["thinking"] == "high"
        assert route["brief"]["profession"]["role"] == "designer"
        assert "baseline or time window of a target" in route["brief"]["on_blocker"]
        assert "options and a recommendation before dependent edits" in route["brief"]["on_blocker"]
        designer = "/root/designer"
        ticket = route["brief"]["ticket"]
        call("dispatch", second, "--agent-role", "designer", "--available", "none", error="already assigned")
        call("bind", first, ticket, "/root/designer_23", error="exact name")
        call("bind", first, ticket, designer)
        call("claim", first, ticket, actor="lead", error="only the bound worker can claim")
        assert call("status", "--prep", prep)["next"] == {
            "action": "dispatch", "cards": [{"id": testing, "agent_role": "tester"}],
        }
        test = call("dispatch", testing, "--available", "none")
        assert test["taskName"] == "tester"
        assert "recovery after partial effects" in test["brief"]["profession"]["guidance"]
        assert call("status", "--prep", prep)["next"] == {"action": "prepare", "step": prep}
        assert call("status")["next"]["action"] == "wait"
        call("dispatch", second, "--agent-role", "designer", "--available", "none",
             "--third-slot", "Separate resource requested", error="already assigned")
        assert call("status")["slots"]["active"] == 2
        private = Path(call("claim", first, ticket, actor=designer)["scratch_path"])
        tester, test_ticket = "/root/tester", test["brief"]["ticket"]
        call("bind", testing, test_ticket, tester)
        occupied = Path(call("claim", testing, test_ticket, actor=tester)["scratch_path"])
        assert private.parent == occupied.parent == project.resolve() / ".loomharness" / "tmp"
        assert private != occupied
        (private / "candidate.tmp").touch()
        (occupied / "another-agent.tmp").touch()
        first_revision = submit(first, ticket, designer)
        assert not private.exists() and (occupied / "another-agent.tmp").is_file()
        continued = call("dispatch", second, "--available", designer)
        assert continued["operation"] == "send_input" and continued["threadId"] == designer
        assert "profession" not in continued["brief"]
        new_ticket = continued["brief"]["ticket"]
        assert ticket != new_ticket
        call("claim", second, ticket, actor=designer, error="invalid assignment")
        opened = call("review-next", "--third-slot", "Review unblocks the navigation milestone")
        assert call("status")["slots"]["active"] == 3
        second_revision = submit(second, new_ticket, designer)
        call("release", testing, "Unused test reservation")

        job = opened["brief"]
        assert opened["taskName"] == "reviewer" and job["revision"] == first_revision
        assert job["profession"]["role"] == "reviewer"
        call("job-bind", job["job"], job["ticket"], designer, error="independent")
        reviewer = "/root/reviewer"
        status = call("status", first, second)
        with ThreadPoolExecutor(1) as pool:
            watch = pool.submit(call, "status", first, second, "--after", status["cursor"], "--wait", 4)
            call("job-bind", job["job"], job["ticket"], reviewer)
            assert watch.result()["jobs"][0][-1] == reviewer
        call("job-claim", job["job"], job["ticket"], actor=reviewer)
        assert call("review-next", "--available", "none")["operation"] == "wait"
        call("review", second, "--expect-revision", second_revision, "--available", "none", error="already assigned")
        call("review-test", job["job"], job["ticket"], first, "--", sys.executable, "-c", "print('PASS')",
             actor=reviewer, raw=True)
        call("verdict", job["job"], job["ticket"], "approve", "Evidence matches", "--revision", first_revision,
             actor=reviewer)
        next_job = call("review-next", "--available", reviewer)
        assert next_job["operation"] == "send_input" and next_job["threadId"] == reviewer
        assert next_job["brief"]["revision"] == second_revision
        job = next_job["brief"]
        call("job-claim", job["job"], job["ticket"], actor=reviewer)
        call("verdict", job["job"], job["ticket"], "approve", "Evidence matches", "--revision", second_revision,
             actor=reviewer)

        promotion = project / "promotion.json"
        stage_check = project / "stage-check.txt"
        stage_check.write_text("Navigation passed on staging\n", encoding="utf-8")
        promotion.write_text(json.dumps({
            "target": "production fixture", "revision": first_revision,
            "staged": ["navigation", "style"],
            "include": {"navigation": {"revision": first_revision, "status": "passed", "evidence": stage_check.name}},
            "defer": {"style": "separate release"},
        }), encoding="utf-8")
        release = call("delivery", first, "--revision", first_revision, "--target", "production fixture",
                       "--action", "publish", "--effects", "service", "--authority", "test owner",
                       "--promotion", promotion.name, "--available", "none")
        assert release["taskName"] == "release"
        delivery = release["brief"]
        publisher = "/root/release"
        call("job-bind", delivery["job"], delivery["ticket"], publisher)
        publisher_claim = call("job-claim", delivery["job"], delivery["ticket"], actor=publisher)
        release_scratch = Path(publisher_claim["scratch_path"])
        assert release_scratch.is_dir()
        finish = ("delivered", delivery["job"], delivery["ticket"], "confirmed at target", "--revision", first_revision)
        call(*finish, actor=publisher, error="needs --live-evidence")
        live = project / "live.json"
        runtime = project / "runtime.txt"
        runtime.write_text(f"Running revision {first_revision}\nNavigation passed\nStyle unchanged\n", encoding="utf-8")
        live.write_text(json.dumps({
            "target": "production fixture", "revision": first_revision, "revision_evidence": runtime.name,
            "checks": {"navigation": {"status": "passed", "evidence": {
                           "path": runtime.name, "line": 2, "contains": "Navigation passed"}},
                       "style": {"status": "unchanged", "evidence": {
                           "path": runtime.name, "line": 3, "contains": "Style unchanged"}}},
        }), encoding="utf-8")
        observed = call("installed", delivery["job"], delivery["ticket"], "--live-evidence", live.name, actor=publisher)
        assert observed["installation"]["status"] == "verification_open"
        assert call("status")["delivery_verification"] == [
            {"job": delivery["job"], "revision": first_revision, "status": "verification_open"}]
        completed = call(*finish, "--live-evidence", live.name, actor=publisher)
        assert completed["state"] == "done" and completed["installation"]["status"] == "verified"
        assert completed["scratch_cleaned"] and not release_scratch.exists()
        assert call(*finish, actor=publisher)["installation"] == completed["installation"]

        candidate = project / "shared-candidate.txt"
        candidate.write_text("The same candidate has two acceptance criteria", encoding="utf-8")
        related = [card("navigation"), card("style")]
        for task in related:
            assignment = call("dispatch", task, "--agent-role", "designer", "--available", designer)["brief"]
            revision = submit(task, assignment["ticket"], designer, candidate, quick=False)
        grouped = call("review-next", "--available", reviewer)
        assert grouped["operation"] == "send_input" and grouped["threadId"] == reviewer
        job = grouped["brief"]
        assert [item["id"] for item in job["cards"]] == related
        assert all(item["revision"] == revision for item in job["cards"])
        call("job-claim", job["job"], job["ticket"], actor=reviewer)
        verdict = call("verdicts", job["job"], job["ticket"], "-", actor=reviewer, stdin=json.dumps([
            {"task": related[0], "revision": revision, "decision": "approve", "note": "Navigation matches"},
            {"task": related[1], "revision": revision, "decision": "changes", "note": "Style evidence is missing"},
        ]))
        assert verdict["state"] == "mixed"
        assert call("show", related[0], "--brief")["state"] == "accepted"
        assert call("show", related[1], "--brief")["state"] == "open"
        dependent = call("add", "--role", "docs", "--title", "Document navigation", "--scope", "navigation.md",
                         "--criterion", "Matches accepted navigation", "--resource", "docs", "--hours", "0.5",
                         "--after", first)["id"]
        reuse = call("dispatch", dependent, "--agent-role", "designer", "--available", designer)
        assert reuse["operation"] == "send_input" and reuse["threadId"] == designer
        brief = reuse["brief"]
        assert brief["scope"] == "navigation.md" and brief["acceptance"] == "Matches accepted navigation"
        dependency = brief["prerequisites"][0]
        assert dependency["id"] == first and dependency["revision"] == first_revision
        assert (project / dependency["artifact"]).is_file() and dependency["evidence"] and dependency["review"]
        call("release", dependent, "Dependency brief checked")
        custom = card("docs", "localization")
        specialist = call("dispatch", custom, "--available", "none")
        assert specialist["taskName"] == "localization"
        assert specialist["brief"]["profession"]["guidance"] == "Compare the translated text against source meaning and layout."
        print("PASS: named roles, scoped slots, repeat assignments, event status, shared-revision batching and separate verdicts")


if __name__ == "__main__":
    main()
