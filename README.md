<div align="center">
  <img src="https://cdn.jsdelivr.net/gh/ppqq521/quotapilot@main/docs/assets/hero-quotapilot.png" alt="QuotaPilot" width="100%">
  <h3>Multi-agent orchestration · quota/cost-aware routing · live quota cockpit for Google AI Pro / Ultra</h3>
  <p>
    <a href="https://github.com/ppqq521/quotapilot/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/ppqq521/quotapilot/actions/workflows/ci.yml/badge.svg"></a>
    <a href="https://github.com/ppqq521/quotapilot/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/ppqq521/quotapilot?style=flat-square"></a>
    <img alt="Python" src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white">
    <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/github/license/ppqq521/quotapilot?style=flat-square"></a>
  </p>
  <p><a href="README.zh-CN.md">简体中文</a> · <b>English</b></p>
</div>

> **In one line:** turn 7 disjoint quota pools into one live dashboard, plan work by *capability × real cost* — **dry-run by default, and the merge key always stays with a human.**

---

## 🎬 Demo

<img src="https://cdn.jsdelivr.net/gh/ppqq521/quotapilot@main/docs/assets/cockpit-demo-en.gif" alt="QuotaPilot cockpit demo" width="860">

> The screen recording is from an earlier build; the product display name is now **QuotaPilot** (technical identifiers such as `fleet_hub` / `FLEET_*` stay unchanged).

## 😩 Why it exists

- **The pools don't talk to each other**: Antigravity weekly, Claude 5h rolling, Flow credits, Colab CU, Drive, AI Studio, GCP credits — different reset cadences, different units.
- **Intuition loses money**: you burn a nearly-empty pool while another sits 100% idle, or hand work to a "capable but expensive" model with zero visibility.
- **Compute has a price**: cache hits, context cliffs, and off-peak discounts can make the same task cost several times more.

## ✨ Features

- **7 pools, live** — read straight from the local Language Server: balance, reset countdown, and last-7-day API-equivalent cost in one screen.
- **Zero-token routing verdict** — pure computation tells you which pool / model to use right now, at zero compute cost.
- **Advisory orchestration (Phase A)** — `pro plan` turns a goal into a DAG + assignments + cost estimate, always `executed=false` (plan only).
- **Semi-auto execution (Phase B)** — `pro dispatch` hands off to Paseo, **dry-run by default**, with an independent verifier, Yellow-Zone approval, and a kill switch.
- **Deep research** — `gpt-researcher` with your own provider / local model; never touches the Google Gemini/Antigravity/Flow compute pools.
- **Privacy mask** — `?privacy=1` redacts emails and `$HOME` paths for safe screenshots.

## ⚡ Quick start

```bash
git clone https://github.com/ppqq521/quotapilot.git
cd quotapilot && python3 -m pip install .
pro daemon      # open http://127.0.0.1:7788
```

> Requires **Python ≥ 3.11**. macOS/Linux can install a background service (`pro service install`); Windows runs `python bin/fleet daemon` in the foreground. First run: `cp .env.example ~/.config/pro-maximizer/secrets.env && chmod 600 ~/.config/pro-maximizer/secrets.env`.

Use HTTP Basic login with username `quotapilot` and the generated password in `cockpit.password` beside `fleet.sqlite` (under `FLEET_STATE_DIR`). For Prometheus, mount this file read-only at the path configured in `deploy/prometheus.yml`.

## 🧭 How it works

```
goal → intake → DAG(taskgraph) → agent_registry(capability × quota × real cost)
     → router scoring → Paseo parallel execution → verifier
     → human Yellow-Zone approval/merge → value ledger
```

Two pillars: **Paseo (:6767)** for coding / diffs / approvals, **QuotaPilot (:7788)** for cross-pool telemetry & governance; OpenMausBot (:8799) is an optional add-on. See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and [`AGENTS.md`](AGENTS.md).

## ⚙️ Config & CLI

<details>
<summary><b>Common config</b> (full list in <a href=".env.example">.env.example</a> / <a href="docs/PRO-PROFILE.md">docs/PRO-PROFILE.md</a>)</summary>

| Key | Default | Notes |
|---|---|---|
| `FLEET_PLAN` | `pro` | `pro` / `ultra5` / `ultra20` |
| `FLEET_SUBSCRIPTION_MONTHLY_USD` | `19.99` | Real monthly price for ROI |
| `FLOW_MONTHLY_CREDITS` / `COLAB_MONTHLY_CU` | `1000` / `200` | Baselines; `0` = auto-calibrate |
| `PAID_API_MONTHLY_USD` | `10` | Paid API / GCP credit baseline |
| `FLEET_PORT` | `7788` | Cockpit port (loopback only) |
| `PASEO_URL` | `http://127.0.0.1:6767` | Paseo endpoint |
| `FLEET_PRIVACY_MODE` | `0` | `1` masks emails & paths |

</details>

<details>
<summary><b>CLI cheatsheet</b> (`pro`, aliases `fleet` / `ultra`)</summary>

| Command | Purpose |
|---|---|
| `pro status [--json]` | Pools / Burn Advisor / wheels / tasks |
| `pro plan "<goal>"` | Advisory plan (no execution) |
| `pro dispatch [--run]` | Dispatch to Paseo (dry-run default; `--kill` supported) |
| `pro research "<topic>"` | Deep research (own provider / local model) |
| `pro refresh-telemetry` / `pro sync-gcp-credits` | Refresh probes / headless GCP credits |
| `pro paseo-pair` / `pro daemon` / `pro service` | Pair Paseo / run daemon / manage service |

</details>

## 🔒 Security & privacy

- **Loopback only**: the cockpit binds `127.0.0.1`; never expose it publicly — remote access goes through Paseo Relay (E2E/TLS/pairing).
- **CSRF + Origin**: state-changing `POST` routes enforce a CSRF token and same-origin check.
- **Secrets outside the repo**: credentials live only in `~/.config/pro-maximizer/secrets.env` (`0600`), never in the DB, never echoed into HTML.
- **Conservative by default**: automation defaults to off / sandbox / dry-run; **merging to `main` is always human**; a kill switch stops everything instantly.

## 🗺️ Roadmap

- **Phase A advisory router** ✅ merged `main` · `pro plan` / `/api/plan`
- **Phase B semi-auto executor** ✅ merged `main` · `pro dispatch` + verifier + Yellow-Zone approval
- **Phase C full autonomy + learning + multi-host** ✅ merged `main` · `pro value` / `pro schedule`
- **Phase D production hardening MVP** ✅ merged `main` · sandbox policy / `/metrics` / events / learning loop / multi-host discovery
- **QuotaPilot v1.0 GA** 🚧 in progress · scope and gates in [`docs/RELEASE-PLAN.md`](docs/RELEASE-PLAN.md)

See [`docs/ROADMAP.md`](docs/ROADMAP.md) and [`docs/RELEASE-PLAN.md`](docs/RELEASE-PLAN.md).

## 🤝 Contributing & license

Issues and PRs welcome; please run `python3 -m unittest discover -s tests -v` (**154 tests** before the v1.0 candidate; record the exact candidate SHA in the release log) before submitting. Rules in [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`AGENTS.md`](AGENTS.md).

Inspired by and derived from **Google AI Ultra Maximizer** (<https://github.com/IMYin/google-ultra-maximizer>, MIT). Original copyright retained in [`LICENSE`](LICENSE); acknowledgements in [`CREDITS.md`](CREDITS.md). **MIT License** © QuotaPilot Contributors.

## ⭐ Star History

[![Star History Chart](https://api.star-history.com/svg?repos=ppqq521/quotapilot&type=Date)](https://star-history.com/#ppqq521/quotapilot&Date)
