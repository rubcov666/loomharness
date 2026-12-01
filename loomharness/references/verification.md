# Project plans and repeat compilation

For short questions such as “What is next?” or “What is done?”, the hook reads up to five plans or handoffs from an enabled project. It tries HANDOFF.md, TASKS.md, PLAN.md, STATUS.md and SESSION.md, then text variants and supported localized filenames. Customize Markdown, text, CSV/TSV and state paths with an optional `.codex/harness-plan.json`.

```json
{
  "documents": ["HANDOFF.md", "docs/Plan.txt"],
  "state_files": ["reports/decisions.csv"],
  "counts": {
    "file": "reports/tasks.csv",
    "column": "status",
    "values": ["done", "in progress"]
  }
}
```

`documents` replaces the default list. The hook reads up to five local UTF-8 documents of up to 256 KiB each and one table up to 512 KiB. CSV defaults to comma and TSV to tab. For a regional CSV set `"delimiter": ";"` in `counts`. Require a header and consistent field counts. The summary gives total rows, exact category counts and an other count. Use the native application for live cloud data or formula results.

`state_files` lists additional paths that require an evidence read before an `apply_patch` edit. Specify exact project-relative paths with `/`. For cloud records and other tools, the agent follows the skill's verification rules.

## Compilation

Use the project's ordinary build and cache rules. For standalone Java sources, the skill helper takes a complete source list, ordered dependencies and the Java version. Set `JAVA_HOME` or `--jdk` to the JDK root. For example, in a Java 21 test client project, substitute the installed script and project paths in the following command.

```sh
python /path/to/loomharness/scripts/javac_cache.py --cache-dir .cache/javac --release 21 --jar lib/format.jar src/ReportExport.java
```

Use `python3` on macOS or Linux. Repeat `--jar` for each JAR. On success stdout gives the absolute class directory for the next classpath. Compilation uses UTF-8, disables annotation processors and excludes implicit sources. For modules, code generation, special flags or implicit dependencies, use the original build command.

The helper hashes sources, JARs and compiler components and verifies the cached class list and contents. Javac diagnostics go to stderr. Warnings cause recompilation on the next call. Successful compilation confirms the classes exist. Run the test against that directory and check the claimed user result. Unused cache directories can be removed.

For an existing build script, pass `--path-file` pointing to a fresh file for this run. After exit 0, read the UTF-8 path and use it in the classpath. Exit 65 indicates a compiler error. Fall back to the original compiler command for unavailable caches or unsupported inputs. This mode also checks JARs for embedded sources and annotation processors that need the project's usual javac settings.

## Feedback and audit coverage

Enabled prompt hooks record the user's text locally. Codex can recover messages added mid-turn from its local rollout at the next note check or supported stop event. It reads only the new bytes after the first pass. For clients without a prompt callback, use `harness.py notes add - --source MESSAGE_ID` and supply the actual user text on stdin. Set `LOOMHARNESS_SESSION_ID` or pass `notes --session ID` if the host does not supply a chat ID.

Use `harness.py notes list` for newly recorded notes, `notes show ID` for the full text or saved review, and `notes list --all --after ID` for history. Read a full note if its preview omits a detail. Keep closed notes out of routine prompts. List each distinct requirement, even when the user sent several in one message. Use `notes review FILE` or `notes review -` to save a batch. For a conversation-only message with no new requirement, record a `dismissed` reason.

```json
[{"id":7,"items":[
  {"request":"Show equipment stats before payment","status":"open","evidence":"Verified on staging only"},
  {"request":"Confirm the auction buys the exact lot","status":"verified","evidence":"Running revision and lot receipt"}]}]
```

In a broad audit, add `audit` to the review with `normal`, `boundary`, `alternatives` and `recovery` keys. Give each a status and evidence. Use `verified` for checked behavior, `open` for an evidence gap, and `na` with a reason where an edge cannot occur. Check empty or partial state, acceptance thresholds, alternate actors and routes, retries after partial effects, and races when relevant. One successful normal case leaves the other audit areas unresolved.

Run `notes check ID [ID ...]` before closing a task, or omit IDs when closing the full scope. A check with pending, open or deferred notes exits nonzero. Report those gaps explicitly and keep their records for the next turn. Checking installed behavior and staged behavior requires evidence for the corresponding environment.
