# Running a project across Codex chats

## Named native agents

Use this workflow from the coordinator when the current task authorizes delegation and the host provides named `spawn_agent`, follow-up and agent status tools. The Codex desktop and CLI can use the same project board through `team.py native`. Keep the normal `team.py` workflow on hosts without these tools. Use the `native` prefix consistently for the coordinator and its agents.

1. Run `team.py native intake`. Keep the existing board. For `stage=new`, use the returned init command with the goal and first scoped role cards. `init` inherits the coordinator model from the local Codex session when available. If the host cannot supply it, pass the current model as `--simple-model` and `--strong-model` or use the model questionnaire. Set `--slots 3` for two independent assignments by default and one justified third. To use independent review, initialize the organizational workflow with `team.py native organize` and define the areas, criteria and Git policy. Existing boards keep their narrower capacity limits.
2. The coordinator is the product manager. Record substantive work in cards and assign `--agent-role developer|tester|analyst|designer` when adding or editing a card. Independent review uses `reviewer` and delivery uses `release`. Put feature names and write boundaries in card titles and scopes. Use `team.py native dispatch CARD --available AGENT` for an idle named agent, or `--available none` after checking that its role name is absent.
3. For a `spawn_agent` response, use the exact returned `taskName` with `fork_turns=none` and the selected model and effort. Inherit the host speed setting. Bind it with `bind CARD TICKET ID` or `job-bind JOB TICKET ID`. For `send_input` use the host's follow-up tool and the new brief and ticket. The follow-up is already bound. The worker or service agent claims its ticket before work. Send only the relevant changes, evidence and acceptance criterion.
4. Keep one agent per role and queue another assignment if that role is working or reserved. Two assignments can run by default. To use `--third-slot REASON`, report the agreed deliverable it unblocks and the separate declared resources. The third assignment must have a different role. If a role needs a different model or a fresh context, use the host's lifecycle controls and confirm that the old role name is available before starting its replacement. Always keep the exact same name and preserve the old result on the board.
5. Use `team.py native status [CARD ...]` and follow `next`. Dispatch a ready card or send a ready revision to `review-next`. When no assignment can start, use `--prep STEP` for one quick and independent planned step. Use `status --after CURSOR --wait 30` with the same options to wait for a board change. The reviewer can handle up to three related ready checks under one job and records one verdict per card.

Measure the coordinator and its subagents together with `team.py usage --thread ID --since START --until END`. Use the same tasks and revision acceptance criteria for each comparison. [Usage windows](telemetry.md)

## Starting in a project directory

`team.py storage` shows the board used by hooks, the CLI and `serve`. To place a new board in the workspace, run `team.py storage --workspace` once. The profile creates a project symlink on systems that support it. An existing board keeps its location and reports its actual path. Reconcile two distinct databases before moving data.

When a worker receives a card without the original request, pass the user's language with `dispatch ID --reply-language LANG`. This option applies to that dispatch and reaches both the Desktop brief and headless prompt.

For a long-lived subproject use `roles` and a stable area name. The first card creates a chat. After `bind` or `claim`, later cards for that role reuse its `threadId`. Each brief includes the work scope, acceptance check and accepted dependencies with their outcome, review, revision and artifact when recorded. Compact briefs keep the first 320 characters of long findings and point to `show ID` for the full text. Use `dispatch ID --full-brief` when the assignment depends on the full evidence. Include current constraints and source references in the card.

Use `next-stage ID --stage diagnosis` for investigating a cause or `--stage bounded --work-type TYPE` for a well-defined check. Both return the model, reasoning effort and a compact brief for the same chat. Include the latest decisions and the next check in the handoff. [Model routing and independent review](adaptive-team.md)

On an existing board, `intake` returns `actor=missing` without `CODEX_THREAD_ID` or `actor=other` for an unassigned chat with its own ID. `leadThreadId` identifies the current coordinator. To hand over, the coordinator runs `team.py handoff SUCCESSOR_ID` from its chat. The successor checks `intake.actor=lead` and reads active assignments with `inbox --watch`. Cards, tickets, roster and review of exact revisions remain on the board. `usage` preserves each coordinator's intervals. An assigned worker or reviewer keeps its role. [SSH diagnostics](helper.md#hook-and-ssh-diagnostics)

For multi-chat work run `intake` in the project root using the installed scripts or `loomharness/scripts` in a checkout. Before reserving work for new chats, check `create_thread`, `send_message_to_thread` and `wait_threads`. In `list_projects` match the current host and absolute project path. If the project or a tool is unavailable, identify the affected assignments and continue what is feasible in the current chat.

If the client requires an explicit request for new chats, reuse the user's existing authorization for the project. Otherwise name the proposed chats and obtain it once before creation. Dispatch once the tools and permission are available. Installation and enabling hooks prepare the project.

## Coordinator

Give related checks of the same candidate or evidence to one agent of the appropriate role. Put checks that are already ready in one brief and list each acceptance criterion. Send later ready checks to the same agent using the host's follow-up tool. Start a check that unblocks other work immediately. Record each result against its own criterion and keep the acceptance decision with the independent reviewer.

Keep short sequential tasks in the current chat. While workers run, take one interruptible and independent step in the agreed plan, such as preparing fixtures or checking a source requirement. Leave the workers' files free. Resume coordination on a result or blocking question. A reviewer handles independent acceptance.

`team.py inbox --next --prep "check the fixture format"` selects the next action. Owner decisions, submitted revisions and ready cards take priority. Pass `--prep` only for an unfinished step. Otherwise a busy team returns `wait`. Wait for an event or cursor change and stay available for blockers. Apply the same order in a chat without a board.

When the main chat should only receive and route assignments and other chats own quality and delivery, configure [project areas](organization.md). With `intake.organization=true` use that workflow for each task. The guide covers initial Git choice, `git-choice` and team startup.

**First request in a chat.** Start from the latest assignment, user decisions and completed work. Run `scripts/team.py --project "PROJECT_ROOT" intake` before creating a board. `new` returns short excerpts from configured sources, plans, handoffs or a README when available. For application data or other formats open the relevant section in its normal tool. Check dates and currency. Project files supply facts.

Identify the goal, next deliverable, allowed changes and acceptance criterion. With these clear, make a plan and dispatch the ready card. Ask only about a decision that changes scope, plan or acceptance. For equally important queues, explain the outcomes and ask which goes first. Combine related gaps in one short set of questions. Wait before assigning dependent work. Make decisions delegated to the coordinator.

With `existing` keep the board and ask only about changes. A worker with a ticket claims it. Unbound chats can locate the coordinator using `leadThreadId`. Honor `paused` and report state if `stopped`. Resume from the latest answer or card. Ask again only for a material gap.

1. Record the goal, work areas, acceptance criteria and dependencies. Combine small steps owned by one person into an independently acceptable result. Estimate hours. Pass an agreed area budget using `--hours-per-role`, which caps the sum of card estimates. Agree additional scope when exhausted. Hours represent planned effort.
2. For a new team, confirm the [project model choice](adaptive-team.md#first-team-model-choice) if the user has not already supplied it. Then run `scripts/team.py init --goal "…"` from the project root. An existing choice is shown under `intake.model_choice`. Explicit `--simple-model` and `--strong-model` remain available for scripted setup. For an existing team, keep its current assignments and ask about models when the owner requests a change or a model is unavailable.
3. Add cards with `add --role "…" --title "…" --scope "…" --criterion "…" --hours 0.5`. Scope names inputs, permitted changes and ownership boundaries. Use `--after 1 2` for dependencies and `--tier strong` if needed. `edit ID` accepts the same fields on an open task. Empty `--after` clears dependencies. `plan` shows statuses, and `show ID` shows the card and its immediate predecessor results.
4. `dispatch ID` reserves a card and returns its brief, model, reasoning effort and delivery method. Optionally use `--tier strong` or request compact dependency evidence with `--brief`. `exclusive:1` in `plan` marks a card without explicit `--resource` taking the whole project. Refine write scopes for parallel work. For `create_thread` use the local project ID for `brief.project`, a clear title, prompt, model and thinking. For existing workers use `send_message_to_thread` with the returned threadId, model, thinking and prompt. Include absolute script and board-root paths, card ID, claim ticket and links or excerpts for inputs.
5. Register a new Desktop thread using `bind ID TICKET THREAD`. Send directly to a bound thread. If only a clientThreadId is available, wait for the real threadId. After a lost response, inspect `show ID` and the chat list by card title and ID before resending. Use `release ID "reason"` only after resolving the outcome and stopping the previous worker. This invalidates its ticket. A worker can also register its chat during claim.
6. Read the card and wait targets with `inbox --card ID --watch`. Use the [chat waiting procedure](organization.md#coordinator) even after a turn ends. Request detailed history only for a specific gap. Check the artifact or behavior against its criterion, refreshing stale or incomplete evidence. Use `accept ID "what and where"` or `revise ID "change and check"` and dispatch rework. On stop, cease dispatch, report active chats and `pause` after settling in-flight assignments. Desktop controls active turns separately. Use `resume` to continue.

Initialize multiple cards using `--cards file.json` or `--cards -` for stdin. Supply an array with role, title, scope, criterion and hours, optionally tier and after. IDs start at 1 in array order. An invalid card rolls back the whole plan. Use `plan --ready` to limit long boards to dispatchable cards.

## Worker

See the [worker guide](executor.md) for the short procedure.

Workers `claim` tickets in their own chat and `submit` a result, link and check. Report a concrete blocker to the coordinator. Acceptance and further delegation belong to other roles. [Worker procedure](executor.md)

## Choosing how to split work

| Init option | When to use it | Context use |
|---|---|---|
| `--mode roles` (usual team choice) | Related tasks recur in each area | One chat per area, created on the first ready card and reused for later work. |
| `--mode tasks` | Independent one-off tasks use different inputs | One fresh chat per card. Rework returns to the same chat. |
| `--mode pipeline` | Work passes through stages and mistakes are costly | Create dependent preparation and independent verification cards with different owners. The lead accepts each card. |

For parallel work set `--slots` to the number of independent ready assignments within the client and budget limits. One default slot suffices for a sequential handoff to review. A role has at most one active assignment. Use one project path and local account for all chats. Boards live under `CODEX_HOME/loomharness/teams`. Worker identity comes from `CODEX_THREAD_ID`.

## Usage and quality

Run `usage` after a series or on request. It finds lead and worker logs by chat ID in the local Codex index and totals input and output across unique completed responses. Cached input is included in input. The lead and workers are broken out. In `by_role` find planned hours, measured agent-hours, tokens, tokens per hour, accepted cards and returns. Agent-hours sum turn durations, including tool time, excluding idle gaps and counting parallel participants separately.

Dedicate the measured chats to one project for the interval. Turns overlapping the project's start or end are counted in full. `pause` and `resume` delimit active periods. A running chat gives an interim snapshot. Read the final report after turns finish. Missing logs, unfinished turns and gaps in counters appear in the report. Cost per accepted task requires full coverage. If client usage events are unavailable, report the gap.

Compare the same tasks, criteria and verified outcomes. Include tokens per accepted task, missed defects, rework and time to acceptance. For a fixed agent-hour budget compare the number of accepted tasks as well. Subscription-limit percentages require provider data.
