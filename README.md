# QuotaPilot

**QuotaPilot** — a plan-aware control plane and live quota telemetry cockpit for Google AI Pro / Ultra subscriptions.

It keeps the original local quota probes, SQLite state, quota advisor, Paseo / OpenMausBot bridges, Git Worktree approval flow, and local cockpit, while replacing Ultra-specific assumptions with a configurable **Pro Profile**.

## Pro profile

- Defaults to `FLEET_PLAN=pro` and Pro branding.
- Includes official baselines: Pro `1,000 Flow / 200 CU / $10 Cloud / 5 TB`, Ultra 5x `10,000 / 1,000 / $40 / 20 TB`, Ultra 20x `25,000 / 2,000 / $100 / 30 TB`.
- Auto-calibration remains available by setting Flow / Colab baselines to `0`.
- Computes ROI from your configured monthly price instead of hardcoded Ultra pricing.
- Supports coding and triage model overrides.
- Shows only the `$10` credit preset in Pro mode.
- Prefers `~/.config/pro-maximizer/` while detecting legacy Ultra / QuotaPilot configs.
- Fixes the wheel entrypoint so installed `pro` / `ultra` / `fleet` commands work.
- Stops echoing notification URLs into rendered HTML.

## Install

```bash
./scripts/bootstrap.sh --minimal --start-service
# or
python3 -m pip install .
pro daemon
```

Open <http://127.0.0.1:7788>.

On Windows, run `python bin/fleet daemon` or `python -m fleet_hub.cli daemon` in the foreground. The `launchd` / `systemd` service installers remain macOS/Linux-only.

## Configure

```bash
cp .env.example ~/.config/pro-maximizer/secrets.env
chmod 600 ~/.config/pro-maximizer/secrets.env
```

```dotenv
FLEET_PLAN=pro
FLEET_SUBSCRIPTION_MONTHLY_USD=19.99
# Official Pro baselines; set Flow/Colab to 0 for auto-calibration
FLOW_MONTHLY_CREDITS=1000
COLAB_MONTHLY_CU=200
PAID_API_MONTHLY_USD=10
FLEET_AUTO_CALIBRATE=1
# FLEET_CODING_MODEL=antigravity/gemini-4-neon
# FLEET_ROUTING_TRIAGE_MODEL=antigravity/gemini-4-hydrogen
```

## Official plan differences (November 2026)

| Item | Google AI Pro | Ultra 5x | Ultra 20x |
|---|---:|---:|---:|
| US monthly price | $19.99 | $99.99 | $199.99 |
| Gemini / Antigravity | 4x base; 5h + weekly limits | 5x Pro | 20x Pro |
| Flow monthly credits | 1,000 | 10,000 | 25,000 |
| Colab Compute Units | 200 | 1,000 | 2,000 |
| Google Cloud monthly credits | $10 | $40 | $100 |
| Drive / Gmail / Photos storage | 5 TB | 20 TB | 30 TB |
| Project Genie | No | Yes | Yes |
| YouTube | Premium Lite individual | Premium Family | Premium Family |

Paid Pro includes Gemini 4 Neon/Carbon/Argon/Hydrogen, Orchestrator, and Claude Sonnet/Opus 5.5 in Antigravity. The main differences are quota, priority, and Ultra-only benefits.

Sources: [Google AI plans](https://one.google.com/intl/en_us/about/google-ai-plans/), [Antigravity Plans](https://antigravity.google/docs/plans/), [Antigravity Models](https://antigravity.google/docs/models/), [Flow Credits](https://support.google.com/flow/answer/16526234?hl=en).

## Boundaries

- Antigravity quotas come from the local Language Server response; unavailable models/windows are not invented.
- Flow / Colab use official plan baselines by default; set them to `0` for auto-calibration.
- Project Genie is Ultra-only, so the Pro card shows Google Flow without Genie branding.
- Flow, Colab, and GCP still require their own CLI/login sessions.
- The AI Studio card is a Pacific-midnight reset clock, not live daily usage.
- GCP credits are a manually synced billing snapshot.
- Keep the cockpit on loopback; do not expose it directly to the internet.

## Test

```bash
python3 -m unittest discover -s tests -v
bash -n scripts/bootstrap.sh
```

## Acknowledgements / 致谢

QuotaPilot is inspired by and derived from the open-source project **Google AI Ultra Maximizer** (<https://github.com/IMYin/google-ultra-maximizer>, MIT License — by its authors and contributors). Sincere thanks to the original project for its architecture and ideas. The original copyright notice is retained in [LICENSE](LICENSE) as required by the MIT License.

MIT License.
