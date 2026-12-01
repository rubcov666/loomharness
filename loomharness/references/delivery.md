# Delivering a result

[Independent acceptance](review.md) · [Coordinator procedure](organization.md)

After acceptance the coordinator assigns one delivery chat with `delivery ID [ID ...] --revision HASH --target "exact destination" --action prepare`. It can prepare a package and instructions. For actual delivery use `--action publish --effects handoff --authority "owner request"`. Include `git` or `service` effects and the exact target when separately authorized. Choosing Git at setup does not itself authorize publication. Follow the applicable access and confirmation rules.

Package the agreed revision. For accepted changes with different hashes, create a dependent integration card, verify the combined build or archive and deliver that revision. The release queue is sequential. The worker uses `job-claim` and checks the actual destination, revision, previous attempt and recovery path for a changing service. Verify the result at the destination, such as downloaded bytes and hash, recorded version or application availability. Record `delivered JOB TICKET "what and where verified" --revision HASH`.

## Production promotion

Record every change from the staging inventory, including changes that stay on staging after a partial release. Save the production target, tested revision, staged IDs, included changes with passing test evidence for that revision, and deferred changes with reasons.

`context.py promotion-check PLAN` verifies that the inventory matches the release plan. Use `delivery --promotion PLAN` to attach the plan to a published delivery job. After deployment, read the running service's revision and obtain positive evidence for every included change. Service availability is one check. The required behavior may also need a focused runtime or installed-artifact check.

Use `context.py promotion-check PLAN --live LIVE` to compare with the saved observations. Use `delivered --live-evidence LIVE` to finish a tracked production delivery. Keep the delivery open when a running revision or included check is unconfirmed.

```json
{
  "target": "production",
  "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "staged": ["import-fix", "new-scheduler"],
  "include": {
    "import-fix": {
      "revision": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "status": "passed",
      "evidence": "staging artifact and focused import test report"
    }
  },
  "defer": {"new-scheduler": "load acceptance check is pending"}
}
```

The live report uses the same `target`, the observed running `revision`, and `checks` keyed by included change ID. Each check has `status: "passed"` and an `evidence` reference.

If the external outcome is unknown, keep the job active, inspect the destination and tell the coordinator. Inspect it with `job JOB`. Once cancellation is confirmed the coordinator can run `job-cancel JOB "verified outcome"`. Access grants, hosting rules and service permissions are enforced by the executing tool.
