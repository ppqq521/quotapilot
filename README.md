# QuotaPilot

English · [简体中文](README.zh-CN.md)

**A local quota dashboard and task planner for Google AI Pro and Ultra users.** Before starting a job, check how much quota is left, when it resets, and which agent fits the work and your budget. You can use the dashboard and planner on their own, then connect Paseo when you want to dispatch work.

![QuotaPilot cockpit showing quota balances and routing recommendations](docs/assets/cockpit-demo-en.gif)

*The recording shows an earlier version of the cockpit.*

## Start the cockpit

On macOS or Linux, use Git and Python 3.11 or newer. In a terminal, run:

```bash
git clone https://github.com/ppqq521/quotapilot.git
cd quotapilot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
pro init
pro daemon
```

Open **[the local cockpit](http://127.0.0.1:7788/)** and sign in as `quotapilot`. On first start, the daemon generates a password. For the source install above, open a second terminal in the repository and run:

```bash
cat "${FLEET_STATE_DIR:-state}/cockpit.password"
```

The daemon runs in the first terminal until you press Ctrl+C. The quota readings available on first launch depend on the tools and accounts connected on this machine. Use `pro doctor` to check which integrations QuotaPilot can find.

## Try a plan before running agents

In the second terminal, activate the same environment and give the planner a concrete task:

```bash
source .venv/bin/activate
pro plan "Add CSV export and tests for empty reports" --budget 2
pro dispatch
```

Read the plan for the proposed tasks, agent assignments and estimated cost. The budget is in USD. The first command saves the plan. The second previews how Paseo would dispatch it. To try planning before connecting quota sources, add `--offline` to `pro plan`.

When you're ready to run work, `pro dispatch --status` shows which execution requirements are still missing. Execution requires Paseo, explicit configuration and `--run`. You review the changes before merging to `main`.

## What to check next

| Question | Where to look |
| --- | --- |
| Which quota pool should I use next? | Open the cockpit or run `pro status` for balances, reset times and routing advice. |
| How do I adjust estimates for my subscription? | Set your plan, monthly price and credit baselines using the [plan configuration guide](docs/PRO-PROFILE.md). |
| How do I share a screenshot? | Open the cockpit with `?privacy=1` to mask email addresses and home paths. Review visible task and project names before sharing. |
| Can I use my own research provider? | The optional `research` extra adds `gpt-researcher` for use with your own provider or local model. |

## Documentation

[Setup from scratch](docs/SETUP-FROM-SCRATCH.md) · [Configuration reference](.env.example) · [Architecture](docs/ARCHITECTURE.md) · [Roadmap](docs/ROADMAP.md) · [Security policy](SECURITY.md)

Contributions are welcome. See the [contributing guide](CONTRIBUTING.md) for the development workflow.

QuotaPilot is derived from [Google AI Ultra Maximizer](https://github.com/IMYin/google-ultra-maximizer) and distributed under the [MIT License](LICENSE). See the [credits](CREDITS.md) for acknowledgements.
