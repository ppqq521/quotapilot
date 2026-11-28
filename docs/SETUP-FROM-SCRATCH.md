# Zero-to-Production Setup Guide (macOS & Linux)

This guide walks any new user from a fresh `git clone` to a fully running **QuotaPilot** setup with `Paseo` mobile control, live **Antigravity Dual-Bucket Quotas**, **Agent Desktop**, **Flow / Colab** probes, and accurate **`$10 / $40 / $50 / $100` Cloud Credit calibration**.

---

## 1. Prerequisites

- **OS**: macOS 13+ (Apple Silicon / Intel) or Linux (systemd user session).
- **Python**: `>= 3.11` (standard library only for core!).
- **Optional (for full wheel stack)**: `git`, `node >= 18` + `npm`, `uv` (or `pip`).

---

## 2. Clone & Bootstrap

```bash
git clone https://github.com/ppqq521/quotapilot.git
cd quotapilot
```

### Minimal Install (Core Cockpit + Burn Advisor + CLI)
```bash
./scripts/bootstrap.sh --minimal --start-service
```

### Full Stack Install (Recommended)
Installs `ultra`/`fleet` CLI + `getpaseo/paseo` + `Aoike123/agy-lens` + `vercel-labs/agent-desktop` + `antigravity-usage` + `caronc/apprise` + Matt Pocock engineering skills:
```bash
# If you use an outbound proxy (e.g. Clash/Shadowrocket), export it first:
# export HTTP_PROXY=http://127.0.0.1:1082 HTTPS_PROXY=http://127.0.0.1:1082 NO_PROXY=127.0.0.1,localhost

./scripts/bootstrap.sh --all --start-service
```

> **Using an External SSD on macOS?**
> Set `export FLEET_WORKSPACE_ROOT=/Volumes/YourSSD` before running `./scripts/bootstrap.sh`. Keep heavy `paseo-home`, `worktrees`, and `npm-global` directories on your external disk while logs stay safely in `~/.config/`.

---

## 3. Auto-Sync Google Cloud Credits (API + VPS + Cloud Spend)

Google Cloud Billing CLI does not expose promotional Developer Program credit balances without BigQuery export. `pro` solves this cleanly with a headless **GCP Billing Credits Probe**:

1. Click **🔄 Auto-Sync GCP Credits** directly on the **Google Cloud / Gemini 赠金池** card in `http://127.0.0.1:7788` (or run `pro sync-gcp-credits`; `ultra` / `fleet` are equivalent aliases).
   - If your browser profile is not signed into Google Cloud Console yet, run **`pro gcp-login`** once to sign in.
2. `pro` automatically reads all `Available` credit grants (filtering out `Expired` welcome credits), sums remaining vs original USD (automatically capturing VPS/GCE/Cloud Run/API deductions!), finds the earliest-expiring tranche, and renders a collapsible breakdown inside the card.
3. Prefer manual calibration instead? Click **✏️ Calibrate** to choose presets (`Pro $10`, `Ultra $50`, `Ultra 20x $100`) or enter your remaining USD offset manually.

---

## 4. Connect Your Phone with Paseo (`getpaseo/paseo`)

1. Ensure the Paseo daemon is running and its bundled Web UI is enabled:
   ```bash
   paseo daemon start
   paseo daemon config set features.webUi.enabled true   # first time only, then restart
   paseo daemon restart
   ```
2. Open the self-hosted Web UI at `http://127.0.0.1:6767/`. Paseo auto-detects installed agent CLIs; confirm **Antigravity** shows as an available provider (Paseo drives it through your existing `agy` CLI over ACP — make sure `agy` is signed in). The QuotaPilot `paseo` card turns 🟢 once the daemon is reachable.
3. On your iPhone / Android **Paseo** app:
   - Open **Settings → your host → Pair Device** (or click **`🔑 Paseo ↗`** on the Paseo card in `http://127.0.0.1:7788`, or run **`pro paseo-pair`**), then scan the device QR shown by the daemon.
   - Direct pairing over LAN / Tailscale keeps everything on your own network; the end-to-end encrypted relay is optional and **off by default** (privacy).

---

## 5. [Optional] Add Unattended Bot Sentinels with OpenMausBot (`milind-soni/OpenMausBot`)

Because **Paseo (`:6767`)** already covers mobile coding, live diffs, Mac GUI control, and tool approvals, **most solo developers do not need OpenMausBot running**. Enable this optional add-on only if you want unattended scheduled routines or a 24/7 containerized BYO Linux VPS:

1. Install & launch OpenMausBot (on macOS, `OpenMausBot.app` owns `This computer` & iPhone QR pairing):
   ```bash
   ultra maus install
   ```
2. Sign your local CLI into the desktop app once (click **Allow** on the card inside OpenMausBot):
   ```bash
   NO_PROXY=127.0.0.1,localhost openmausbot login http://127.0.0.1:8799
   ```
3. Inject the lean **2-bot sentinel team** (`Ultra Chief` + `VPS Cloud Scout` in `#ultra-command`, pinned to `antigravity/claude-sonnet-5-5` so it uses `$0` GCP credits):
   ```bash
   ultra maus apply-team
   ```
4. Under **Settings → AI → Providers → Google Gemini (Antigravity)**, sign in with your Google AI Ultra account. To attach a GCP-funded Linux VPS, configure an SSH alias (`ssh my-vps true && docker -H ssh://my-vps info`) and enter it under **Settings → AI → Other services → Self-hosted VPS**.

---

## 6. Unlock Desktop GUI & Chrome Deep Research (`vercel-labs/agent-desktop`)

On macOS, Accessibility (`AX`) permissions are evaluated per **launching host app**:
1. Run `agent-desktop permissions --guide` inside the **Terminal** or **IDE** (e.g., Antigravity / VS Code / Cursor) where your agents run.
2. In **System Settings → Privacy & Security → Accessibility**, toggle ON both your launching app **and** the `agent-desktop` binary (plus `paseo` if background Paseo agents also control desktop apps).
3. Verify from that same terminal/IDE:
   ```bash
   agent-desktop status
   agent-desktop snapshot --surface dock -i --compact
   ```
   Once granted, both **Paseo** and optional OpenMausBot bots can automate signed-in desktop Chrome (`gemini-web-research`) for Gemini Deep Research and zero-cost AI Studio web audits.

---

## 7. Wire Google Colab & Google Flow Quotas

- **Colab (`2,000 CU/mo`)**: Install and sign into `google-colab-cli` (`colab auth login`). `ultra` reads live CU balance and alerts immediately (`🟠`) if any L4 GPU instance is left billing.
- **Google Flow (`gflow-cli`)**:
  ```bash
  uv tool install gflow-cli --with socksio --with h2
  gflow auth login
  ```
  `ultra` uses `fleet_hub/gflow_wire_probe.py` to cache session cookies headlessly (`--password-store=basic`) and query credits over pure HTTPS (`nzlxg`), so refreshing the dashboard **never opens annoying browser windows**.

---

## 8. Daily Operating Rhythm to Maximize Ultra Value

1. **Morning 5h Warmup**: Run `pro wakeup` (or schedule a `08:00` cron) so your **5-hour Claude Opus 5.5 / Sonnet 5.5** clock starts early (`08:00`, `13:00`, `18:00` = 3 full cycles/day).
2. **Work Primarily in Paseo + `:7788` Cockpit**: Check `http://127.0.0.1:7788` or `pro status` (`ultra` / `fleet` aliases work identically):
   - Route coding/review threads in **Paseo** onto **Claude 5.5** whenever its 5h pool is `100%` and Gemini weekly `< 40%`.
   - Drain expiring **Flow credits** and **Colab CU** during the last week of each month.
   - Run **Batch API** (50% discount) around the 24th if Paid API / GCP credits remain unused.
