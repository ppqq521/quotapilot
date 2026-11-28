# Changelog

## v1.0 GA — 2026-11-28

- Package version: `2.4.0`
- Brand: **QuotaPilot**; technical identifiers remain `fleet_hub`, `FLEET_*`, and `pro` / `fleet` / `ultra`.
- Advisory planning (`pro plan`), assisted dispatch (`pro dispatch`), independent verifier, fixed-SHA human approval, kill switch, budget reservation, and sandbox enforcement.
- Local cockpit at `127.0.0.1:7788`, Prometheus metrics, Apprise notifications, deep research, multi-host discovery.
- Official Paseo Docker image support with Pi provider and Magpie free-model end-to-end verification.
- macOS and Linux clean install / upgrade / uninstall smoke passed; wheel and sdist SHA256 recorded in `docs/RELEASE-ARTIFACTS.md`.

### Safety

- Defaults stay `suggest`, dry-run, and sandboxed.
- Merging `main` remains a human action.
