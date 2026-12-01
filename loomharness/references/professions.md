# Profession guidance

LoomHarness injects one compact guide for the assigned profession. A new named agent receives it on its first assignment. When an existing agent receives another task, its guide is sent again only if it changed or a full brief was requested. A headless invocation receives one guide with its task. The coordinator gets the product manager guide at board intake.

## Practices used

| Profession | Practice adopted in LoomHarness | Source |
|---|---|---|
| Developer | Keep changes small and test the behavior nearest to the changed entry point. | [Google Engineering Practices](https://google.github.io/eng-practices/review/developer/small-cls.html) |
| Tester | Check the actual surface with reproducible observations. Add boundary and recovery cases only when they can change the outcome. | [Anthropic webapp-testing](https://github.com/anthropics/skills/blob/main/skills/webapp-testing/SKILL.md) · [Google review criteria](https://google.github.io/eng-practices/review/reviewer/looking-for.html) |
| Analyst | Turn unknowns into focused experiments. State what the evidence covers and test a competing explanation. | [GitHub technical spike](https://github.com/github/awesome-copilot/blob/main/agents/research-technical-spike.agent.md) · [NIST exploratory analysis](https://itl.nist.gov/div898/handbook/eda/section1/eda11.htm) |
| Designer | Start from the user flow and check the actual interface, including constrained and failed states. Apply the project's design context. | [Anthropic frontend-design](https://github.com/anthropics/skills/blob/main/skills/frontend-design/SKILL.md) |
| Reviewer | Independently assess need, correctness, evidence and risk on the submitted revision. Lead with reproducible findings. | [OpenAI maintainer-review](https://github.com/openai/openai-agents-python/blob/main/.agents/skills/maintainer-review/SKILL.md) · [Google review criteria](https://google.github.io/eng-practices/review/reviewer/looking-for.html) |
| Release | Verify the exact candidate and observe what runs after rollout. Keep a rollback reference and report partial delivery. | [Google Cloud change practices](https://docs.cloud.google.com/docs/cloud-approach-to-change) |
| Product manager | Make the outcome and user constraint explicit, test assumptions, and resolve material choices before assigning dependent work. | [GOV.UK discovery guide](https://www.gov.uk/service-manual/agile-delivery/how-the-discovery-phase-works) |

These are short project-neutral guides. Technology-specific notes, tools and source references are read when they matter to the assignment. The normal LoomHarness rules for user feedback, evidence, approval and safe delivery still apply.

## A future project needs another profession

Use `team.py profession ROLE` to check the catalog. An unknown profession produces a proposal to research and add a compact guide. The title of a task or product area does not require a separate profession. Continue with an established role where its responsibilities already fit.

When the user wants a new guide, compare maintained primary sources and project constraints. Extract only instructions that change work or acceptance. Keep the sources in a project reference and validate the guide with a representative task. Add approved guidance in the project's `.loomharness/professions.json` as a mapping from a lowercase role name such as `localization` to an English instruction of up to 520 characters. A native card can then use `--agent-role localization`. Reuse one agent for that role.
