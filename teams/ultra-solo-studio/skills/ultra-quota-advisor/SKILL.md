---
name: ultra-quota-advisor
description: Query Google AI Pro Maximizer (`pro status --json`) before picking models, dispatching worktrees, triggering `gflow-cli`, or offloading jobs to `colab run --gpu L4`, so available quota is used without surprise spend.
---

# Pro Quota Advisor (`pro` + `OpenMausBot` + `T3 Code`)

You operate inside a **Google AI Pro Maximizer (`Fleet-Hub`)** workspace. The account may expose different models and quota windows from Ultra, so never assume a pool exists. Read live telemetry and the pre-computed `routing` verdict first.

## 1. Check Live State

```bash
curl -fsS --noproxy '*' http://127.0.0.1:7788/api/state
```

Local fallback:

```bash
pro status --json
```

Use `pools`, `routing`, and `advisor` directly. A missing pool, `null` percentage, or stale badge means the value is unknown—do not invent it.

## 2. Routing Rules

1. **Antigravity Gemini (`agy_gemini_weekly`)**
   - Use the returned `pct`, `pct_5h`, `pct_weekly`, and `windows` when present.
   - Preserve scarce weekly headroom for deep synthesis; use the recommended coding model for routine work.
2. **Antigravity Claude / OSS (`agy_claude_5h`)**
   - Only use this pool if the account returns it.
   - Follow the live `routing` verdict and respect both 5h and weekly windows when available.
3. **Google Cloud / Gemini Paid API (`paid_gemini_api`)**
   - Check `remaining_usd` and `earliest_grant.end_date`.
   - Use Batch API or a VPS only when it serves a real task and the user approves spend.
4. **Google Flow / Project Genie (`flow_credits`)**
   - Present storyboard, shot list, and estimated burn before generation.
5. **Google Colab (`colab_cu`)**
   - Offload heavy GPU work, then stop ephemeral sessions and confirm zero active billing.
6. **AI Studio**
   - The current card is a reset clock, not a live usage balance.
7. **Worktree / T3 Code**
   - Use isolated worktrees for multi-file changes.
   - Never push, migrate databases, dispatch CI, or incur cloud spend without explicit approval.
