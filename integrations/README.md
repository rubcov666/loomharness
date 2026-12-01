# LoomHarness integrations

Use compact reads, local metrics and context budgeting in MCP-capable agents. Lifecycle hooks register directly with supported CLIs or use a bridge. The board and background command runner are available through the local CLI. The same run ID and a lightweight local resource snapshot are available through MCP. Clients with native events can wake their coordinator when the wait completes.

| Client | Setup | Edit checks | Prompt hints | Coverage |
|---|---|---|---|---|
| Codex CLI | `install.py --cli codex` | Full | Full | Local installer and hook checks |
| Codex Desktop | Shares `~/.codex` with the CLI | Full | Full | Documented by OpenAI |
| Claude Code | `install.py --cli claude` | Full for Edit, Write and MultiEdit | Full | Simulated lifecycle events |
| Claude Desktop Code tab | Shares `~/.claude` with the CLI | Full | Full | Documented by Anthropic |
| Gemini CLI | `install.py --cli gemini` | Full for write_file and replace | Full | Simulated lifecycle events |
| Antigravity App and CLI | `install.py --cli antigravity` | Full mapping | Startup and stop | Based on vendor documentation, live verification pending |
| OpenCode | `integrations/opencode` | Bridge | Bridge | Prompt delivery observed on OpenCode 1.18.0 for macOS. Local tests cover 1.18 and 2.4 contracts. |
| DeepSeek Harness | `SKILL.md` and `integrations/dsh` MCP bundle | No local hook | Skill | MCP bundle configuration |
| Claude Desktop chat | `claude_desktop_config.json` (MCP) | — | — | Manual MCP configuration |
| Gemini Desktop chat | Remote MCP over HTTPS | — | — | Requires an HTTP-to-stdio wrapper |
| Other MCP agents | `mcp_server.py` | — | — | File reads, search, maps, metrics and context budget |

Codex Desktop and Claude Desktop Code use the same local command-hook settings as their CLIs. One installation serves both. After a local update, an already-open chat receives a short workflow notice once on its next supported prompt or tool callback. A supported editor pauses once before the first edit if the workflow has changed. Codex, Claude Code and Gemini CLI can also refresh at the end of an active turn. Board intake, native status and the command runner can supply the notice when hooks are unavailable and the host supplies a session ID. An MCP process with update support supplies the revised notice on the next successful tool call. Idle chats refresh when they next run. [Codex hooks](https://developers.openai.com/codex/hooks) · [Claude Code hooks](https://code.claude.com/docs/en/hooks) · [Gemini CLI hooks](https://geminicli.com/docs/hooks/reference/)

## Update or repair an installation

Download a fresh copy from `main` and repeat the setup command for your client from that copy. For Codex on any OS, use Python 3.11 or later to run `python -X utf8 install.py --cli codex --project "<project-directory>"`. This restores missing skill files, refreshes the hook commands and returns the activation choice for the target project. Keep the current user profile so its project choices and boards remain available.

Use the same `--project` option on initial installation. To check an existing installation, run its `harness.py setup --cli CLIENT` from the project. Show the question through the client's selectable input tool when exposed. Use the same options in text on clients without one. Run `enableArgv` or `declineArgv` in the reported `cwd` after the user chooses. On approval, use the installed skill in the current chat. Codex activation enables the installed LoomHarness handlers through the local app server and preserves the profile's other hook settings. If `trustReview` lists any handlers, guide the user to **Settings → Hooks** in Codex Desktop when available, or to `/hooks` in the terminal CLI using the same profile. Verify again after the user confirms. A profile with hooks turned off globally requires a separate decision.

## Team setup questions

The [model questionnaire](../loomharness/references/adaptive-team.md#first-team-model-choice) returns the same presets, role questions and confirmation as JSON for desktop and CLI hosts with access to the local board command. Use the native form when the current host exposes it.

| Client | Native input, when exposed in the session |
|---|---|
| Codex | User-input dialog. [App Server](https://learn.chatgpt.com/docs/app-server) |
| Claude Code | `AskUserQuestion` with selectable choices and an Other field. [Tool reference](https://code.claude.com/docs/en/tools-reference#askuserquestion-tool-behavior) |
| Gemini CLI | `ask_user`. Follow the current limits on options and offer text entry for additional IDs. [Tool reference](https://geminicli.com/docs/tools/ask-user/) |
| OpenCode | `question` on clients that support its form. [Tool reference](https://opencode.ai/docs/tools/) |
| Other clients | Use a native form when available. Otherwise ask through ordinary chat or use `model-choice --interactive` in a terminal. |

Headless callers receive a prompt or confirmation in JSON and resume after collecting the answer. An MCP-only chat without a path to the local board command can use the standalone terminal flow. The read-only `harness_promotion_check` tool validates the same staging plan and observed live evidence as the terminal check. Native question rendering does not determine whether a client can apply a model to a separate worker session.

## Long sessions

For native compaction in Codex, Claude Code or Gemini CLI, an MCP budget decision or rebuilding history in a custom client, see [history compaction](../loomharness/references/history.md). The basic adapter needs the active model's window and input size.

## OpenCode

Install the core with `install.py`. Select this repository's bridge directory in the project configuration. OpenCode 1.18 uses `"plugin": ["file:///absolute/path/to/integrations/opencode"]`. OpenCode 2.x uses `"plugins": [{"package": "./integrations/opencode"}]` with a path relative to the configuration. [OpenCode migration guide](https://opencode.ai/docs/build/plugins/migrate-v1)

On the first project prompt, choose whether to enable LoomHarness in the `question` dialog when available. You can also send `LoomHarness on`. To diagnose the edit hook, an edit to `state.json` before an evidence read should give the reason it was blocked. Run `harness.py read <log-path>` in the project with `CODEX_THREAD_ID` set to the current OpenCode session ID, then retry the edit in that session.

By default the bridge calls `~/.agents/skills/loomharness/scripts/harness.py`. Set `LOOMHARNESS_HELPER` for another location and `LOOMHARNESS_PYTHON` for another interpreter.

## DeepSeek Harness

- Copy `loomharness/` with `SKILL.md` into the preset's skill directory.
- The `integrations/dsh` bundle exposes the five file-view, search, code-map, metrics and context-budget tools. Replace `<HELPER>` in `cordis.patch.yml` with the absolute path to `scripts/mcp_server.py`, then install through Plugins → Add plugin.
