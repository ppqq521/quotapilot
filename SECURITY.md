# Security Policy

## Local-Only Threat Model

- The Web Cockpit binds strictly to loopback `127.0.0.1` and must never be exposed directly to `0.0.0.0` or the public internet. For mobile remote access, use `T3 Code` (`T3 Connect` / TLS / pairing authentication).
- State-mutating `POST` routes enforce a persistent CSRF token and same-origin `Origin` checks.
- Credentials live outside the repository in `~/.config/pro-maximizer/secrets.env` (legacy `ultra-maximizer` / `fleet-hub` paths are detected) with `0600` permissions.
- Secret form fields, including notification URLs, are never echoed back into rendered HTML. Leave them blank to keep existing values.
- Headless browser cookies (`gflow_cookies.json`) are stored under `~/.config/pro-maximizer/` with `0600` permissions and are ignored by Git.

## Reporting a Vulnerability

Do not open a public issue containing tokens, cookies, or personal logs. Redact sensitive strings and report security issues privately to the repository maintainer.
