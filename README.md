# QuotaPilot

**English** · [简体中文](README.zh-CN.md)

You’re halfway through a code review when your usual model runs low on weekly quota. Do you switch models or wait for the reset?

QuotaPilot brings Google AI Pro and Ultra quota balances, reset times and model recommendations into one local dashboard. Give it a development task and a budget to see which agent it recommends for implementation, tests and review before work begins. Through Paseo, one plan can draw on the Codex, Claude Code, Pi and Antigravity agents configured on your machine.

![Quota balances, reset times and model recommendations in the cockpit](docs/assets/cockpit-demo-en.gif)

*Compare the remaining quotas and reset times, then look at the recommended model. This recording shows an earlier build. Available readings depend on your connected tools and accounts.*

## Which agents can take a task?

QuotaPilot reads the available agents and models from **Paseo**. It weighs task fit, available quota and estimated cost when planning. You can also pin a step to a particular agent and model. Offline examples use a built-in catalog. Live dispatch uses the providers configured on your Paseo host.

| Integration | Role in a plan |
| --- | --- |
| Codex and Claude Code | Independent agent choices for implementation, tests or code review. |
| Antigravity | Supplies models backed by subscription pools whose quota readings can inform routing. |
| Pi + Magpie | Pi runs the task using a model served through the Magpie gateway. |

**A tested workflow: keep Codex quota available and run the task with Pi.** Across three temporary test projects, QuotaPilot dispatched implementation work through Paseo to Pi using Magpie’s `hy4-flash-free` model. Pi edited files in a separate worktree, an independent verifier ran the unit tests, and a human approved the verified commit for merge. None of those runs used Codex quota. [Read the end-to-end results](docs/RELEASE-MAGPIE-E2E.md)

Optional integrations include **OpenMausBot** for persistent background bots and **gpt-researcher** for research with your own model provider. [Integration architecture](docs/ARCHITECTURE.md) · [Research backend](fleet_hub/deep_research/)

## Try the planner

With Git and Python 3.11+, you can generate a plan straight from the checkout. This example runs offline and skips live quota probes:

```bash
git clone https://github.com/ppqq521/quotapilot.git
cd quotapilot
python3 bin/fleet plan "Implement CSV export and write tests" --offline --budget 2 --no-save --json
```

Assignments from one offline run, excerpted from the JSON output:

| Step | Suggested model |
| --- | --- |
| Analyze test coverage | Gemini 3.8 Flash |
| Write and run tests | Gemini 3.8 Flash |
| Review changes and regression risk | Claude Opus 5.5 |

The $2 budget is a planning constraint. The result includes `executed: false`. Once live quota data is available, the same task can get different recommendations.

## Open the cockpit

From the same checkout on macOS or Linux:

```bash
python3 bin/fleet init
python3 bin/fleet daemon
```

Open [127.0.0.1:7788](http://127.0.0.1:7788/) and sign in as `quotapilot`. The daemon generates a password on first start. From a second terminal in the checkout, read it with:

```bash
cat "${FLEET_STATE_DIR:-state}/cockpit.password"
```

Keep the daemon terminal open, or press Ctrl+C to stop it. For the installed `pro` command and background service, see the [setup guide](docs/SETUP-FROM-SCRATCH.md).

## Everyday commands

| To… | Run from the checkout |
| --- | --- |
| Check quota pools and model recommendations | `python3 bin/fleet status` |
| See which local tools were detected | `python3 bin/fleet doctor` |
| Save a plan using current quota readings | `python3 bin/fleet plan "Implement CSV export" --budget 2` |
| Preview how Paseo would dispatch the saved plan | `python3 bin/fleet dispatch` |

Live dispatch requires a configured Paseo connection, enabled execution settings and an explicit `--run`. You review the changes before merging.

## Documentation

[Setup from scratch](docs/SETUP-FROM-SCRATCH.md) · [Configuration reference](.env.example) · [Architecture](docs/ARCHITECTURE.md) · [Roadmap](docs/ROADMAP.md) · [Security policy](SECURITY.md)

Contributions are welcome. See the [contributing guide](CONTRIBUTING.md) for the development workflow.

QuotaPilot is derived from [Google AI Ultra Maximizer](https://github.com/IMYin/google-ultra-maximizer) and distributed under the [MIT License](LICENSE). See the [credits](CREDITS.md) for acknowledgements.
