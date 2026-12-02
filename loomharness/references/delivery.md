# Delivering a result

[Independent acceptance](review.md) · [Coordinator procedure](organization.md)

After acceptance the coordinator assigns one delivery chat with `delivery ID [ID ...] --revision HASH --target "exact destination" --action prepare`. It can prepare a package and instructions. For actual delivery use `--action publish --effects handoff --authority "owner request"`. Include `git` or `service` effects and the exact target when separately authorized. Choosing Git at setup does not itself authorize publication. Follow the applicable access and confirmation rules.

Package the agreed revision. For accepted changes with different hashes, create a dependent integration card, verify the combined build or archive and deliver that revision. The release queue is sequential. The worker uses `job-claim` and checks the actual destination, revision, previous attempt and recovery path for a changing service. Verify the result at the destination, such as downloaded bytes and hash, recorded version or application availability. Record `delivered JOB TICKET "what and where verified" --revision HASH`.

## Production promotion

Record every change from the staging inventory, including changes that stay on staging after a partial release. Save the production target, tested revision, staged IDs, included changes with passing test evidence for that revision, and deferred changes with reasons. For acceptance that depends on a client or another specific destination behavior, list the separate criteria in `live_checks`.

When the reviewed package and running artifact have different identifiers, set `runtime_revision` to the artifact revision from staging. Point `runtime_evidence` to a saved mapping that contains both revisions. The board still pins the approved package revision.

`context.py promotion-check PLAN` verifies the inventory. MCP clients can use `harness_promotion_check`. For a published production job use `delivery --promotion PLAN`. A `publish` with `--effects service` defaults to production. Set `--environment staging` for a test deployment.

After a tracked publish, observe the revision at the destination and record it with `installed JOB TICKET --live-evidence LIVE`. At this step `LIVE` needs the target, observed revision and its evidence. The job reports an installation with status `verification_open`. Verify every included change at the destination and check that deferrals are absent or unchanged. For visual or interactive changes exercise the normal client against the running revision.

Use `context.py promotion-check PLAN --live LIVE` to check a report. Complete the delivery with `delivered JOB TICKET "what and where verified" --revision CANDIDATE --live-evidence LIVE`. A failed completion with valid revision evidence preserves the installation and the verification error on the job. `plan`, `inbox` and native `status` list pending verification. Use `job JOB` to inspect the full record. To free the delivery slot while checks are outstanding, use `job-cancel JOB "verified outcome and remaining checks"`. A recorded installation stays in `verification_open`. The bound agent can resume it with `job-claim` when the slot is free.

After rollback, record the recovered revision and the recovery check separately from the original acceptance criteria. Leave unmet criteria open in `harness.py notes`. Continue authorized work on a fix. When the remaining paths require an owner decision, present the options and ask before closing with the fallback. Check conditional requests against their stated conditions and record the actual outcome.

```json
{
  "target": "production",
  "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "staged": ["import-fix", "new-scheduler"],
  "include": {
    "import-fix": {
      "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "status": "passed",
      "evidence": {"path": "logs/staging.txt", "line": 12, "contains": "import smoke passed"},
      "live_checks": ["normal-import", "retry"]
    }
  },
  "defer": {"new-scheduler": "load acceptance check is pending"}
}
```

The live report uses the same `target`, the observed running `revision`, a `revision_evidence` reference to the running observation, and `checks` keyed by staged change ID. Included changes need `status: "passed"`. Deferred changes need `status: "absent"` or `"unchanged"`. Each check references live evidence in `evidence`. When the plan lists `live_checks`, include an `observations` map under that change's check. Each named observation needs its own passing status and evidence. Use `status: "failed"` with a `note` to retain the observed defect.

Use readable local files as evidence. Add `line`, `contains` or `sha256` to pin the observation when applicable. The running revision must appear in `revision_evidence` or match an explicitly pinned artifact SHA-256. Paths are relative to the project root for CLI and board commands, or to the plan's directory for the MCP tool. Absolute paths also work.

If the external outcome is unknown, keep the job active, inspect the destination and tell the coordinator. Inspect it with `job JOB`. Once cancellation is confirmed the coordinator can run `job-cancel JOB "verified outcome"`. Access grants, hosting rules and service permissions are enforced by the executing tool.
