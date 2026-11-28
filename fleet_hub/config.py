"""Configuration discovery and hot-reloadable settings for QuotaPilot (QuotaPilot)."""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path


def _discover_hub_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _discover_workspace_root(hub_root: Path) -> Path:
    env_ws = os.environ.get("FLEET_WORKSPACE_ROOT", "").strip()
    if env_ws:
        return Path(env_ws).expanduser().resolve()
    # If installed inside <workspace>/tools/fleet-hub, use <workspace>.
    if hub_root.parent.name == "tools" and (hub_root.parent.parent / "projects").is_dir():
        return hub_root.parent.parent
    return Path.home() / "workspace"


def _discover_cmd_wrapper() -> Path | None:
    env_wrap = os.environ.get("FLEET_CMD_WRAPPER", "").strip()
    if env_wrap:
        p = Path(env_wrap).expanduser()
        return p if p.exists() else None
    found = shutil.which("dev-external")
    if found:
        return Path(found)
    local_candidate = Path.home() / ".local" / "bin" / "dev-external"
    if local_candidate.exists() and os.access(local_candidate, os.X_OK):
        return local_candidate
    return None


def _discover_secrets_path() -> Path:
    env_path = os.environ.get("FLEET_SECRETS_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    config_root = Path.home() / ".config"
    # Prefer this edition's own config, while remaining compatible with
    # legacy installs (pro-maximizer / fleet-hub config directories).
    for name in ("pro-maximizer", "fleet-hub"):
        candidate = config_root / name / "secrets.env"
        if candidate.exists():
            return candidate
    return config_root / "pro-maximizer" / "secrets.env"


HUB_ROOT = _discover_hub_root()
WORKSPACE_ROOT = _discover_workspace_root(HUB_ROOT)
PROJECTS_ROOT = Path(os.environ.get("FLEET_PROJECTS_ROOT", str(WORKSPACE_ROOT / "projects"))).expanduser()
WORKTREES_ROOT = Path(os.environ.get("FLEET_WORKTREES_ROOT", str(WORKSPACE_ROOT / "worktrees"))).expanduser()
ARTIFACTS_ROOT = Path(os.environ.get("FLEET_ARTIFACTS_ROOT", str(WORKSPACE_ROOT / "agent-artifacts"))).expanduser()
STATE_DIR = Path(os.environ.get("FLEET_STATE_DIR", str(HUB_ROOT / "state"))).expanduser()
LOGS_DIR = Path(os.environ.get("FLEET_LOGS_DIR", str(HUB_ROOT / "logs"))).expanduser()
DB_PATH = STATE_DIR / "fleet.sqlite"
SECRETS_ENV_PATH = _discover_secrets_path()
DEV_EXTERNAL = _discover_cmd_wrapper()


def repo_allowlist() -> tuple[Path, ...]:
    """Trusted roots for repositories referenced by _REGISTRY.md."""
    raw = os.environ.get("FLEET_REPO_ALLOWLIST", "").strip()
    if raw:
        return tuple(Path(p).expanduser() for p in raw.split(os.pathsep) if p.strip())
    roots = [PROJECTS_ROOT, WORKSPACE_ROOT, HUB_ROOT]
    if Path("/workspace").is_dir():
        roots.append(Path("/workspace"))
    return tuple(roots)
PLAN_DEFAULTS: dict[str, dict[str, float]] = {
    "pro": {
        "subscription_monthly_usd": 19.99,
        "flow_monthly_credits": 1000.0,
        "colab_monthly_cu": 200.0,
        "paid_api_monthly_usd": 10.0,
        "storage_tb": 5.0,
    },
    "ultra5": {
        "subscription_monthly_usd": 99.99,
        "flow_monthly_credits": 10000.0,
        "colab_monthly_cu": 1000.0,
        "paid_api_monthly_usd": 40.0,
        "storage_tb": 20.0,
    },
    "ultra20": {
        "subscription_monthly_usd": 199.99,
        "flow_monthly_credits": 25000.0,
        "colab_monthly_cu": 2000.0,
        "paid_api_monthly_usd": 100.0,
        "storage_tb": 30.0,
    },
}
if os.name == "nt":
    _default_playwright_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "ms-playwright"
else:
    _default_playwright_dir = WORKSPACE_ROOT / "tools" / "playwright-browsers"
PLAYWRIGHT_BROWSERS_DIR = os.environ.get(
    "PLAYWRIGHT_BROWSERS_PATH",
    str(_default_playwright_dir),
)


_ENV_CONFLICT_RE = re.compile(
    r"(API_KEY|AUTH_TOKEN|OAUTH.*TOKEN|(^|_)TOKEN($|_)|(^|_)SECRET($|_)|"
    r"(^|_)PASSWORD($|_)|(^|_)CREDENTIAL(S)?($|_)|(^|_)KEY($|_))",
    re.IGNORECASE,
)
_ENV_CONFLICT_EXACT = frozenset({
    "ANTHROPIC_BASE_URL", "SSH_AUTH_SOCK", "FLEET_NOTIFY_URLS",
    "GOOGLE_APPLICATION_CREDENTIALS", "DATABASE_URL",
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
    "GITHUB_TOKEN", "HF_TOKEN",
})


def scrub_env(env: "os._Environ[str] | dict[str, str]", keep: "tuple[str, ...] | list[str] | set[str] | frozenset[str]" = ()) -> dict[str, str]:
    """Copy ``env`` without credentials that would override subscription auth.

    Drops every ``*_API_KEY`` / ``*_AUTH_TOKEN`` / ``*OAUTH*TOKEN`` and ``ANTHROPIC_BASE_URL``
    unless explicitly allow-listed via ``keep`` (``FLEET_EXECUTOR_KEEP_ENV``).  Subscription
    OAuth is never forwarded to third-party tooling.
    """
    keep_set = {k.strip() for k in keep if k and k.strip()}
    out: dict[str, str] = {}
    for key, value in env.items():
        if key in keep_set:
            out[key] = value
        elif key in _ENV_CONFLICT_EXACT or _ENV_CONFLICT_RE.search(key):
            continue
        else:
            out[key] = value
    return out


def wrap_cmd(cmd: list[str]) -> list[str]:
    """Prefix an external command wrapper (e.g. dev-external) if present on this machine."""
    if DEV_EXTERNAL is not None and DEV_EXTERNAL.exists():
        return [str(DEV_EXTERNAL), *cmd]
    return list(cmd)


def resolve_tool_bin(name: str, extra_candidates: tuple[Path, ...] = ()) -> Path | None:
    """Locate an external CLI binary on PATH, ~/.local/bin, or known tool directories."""
    found = shutil.which(name)
    if found:
        return Path(found)
    candidates = [
        Path.home() / ".local" / "bin" / name,
        WORKSPACE_ROOT / "tools" / "npm-global" / "bin" / name,
        *extra_candidates,
    ]
    for candidate in candidates:
        if candidate.exists() and os.access(candidate, os.X_OK):
            return candidate
    return None


def detect_ai_hub() -> Path:
    """Locate the shared AI-Projects synchronization directory (Google Drive or local fallback)."""
    env_override = os.environ.get("FLEET_AI_HUB", "").strip()
    if env_override:
        p = Path(env_override).expanduser()
        if p.exists():
            return p

    cloud_root = Path.home() / "Library" / "CloudStorage"
    if cloud_root.exists():
        for gd in sorted(cloud_root.glob("GoogleDrive-*")):
            for drive_name in ("我的云端硬盘", "My Drive"):
                candidate = gd / drive_name / "AI-Projects"
                if candidate.exists():
                    return candidate

    # Fallback via any project's .ai symlink
    if PROJECTS_ROOT.exists():
        for project_dir in sorted(PROJECTS_ROOT.iterdir()):
            symlink_ai = project_dir / ".ai"
            if symlink_ai.is_symlink():
                target = symlink_ai.resolve()
                if target.parent.exists():
                    return target.parent

    return WORKSPACE_ROOT / "AI-Projects"


@dataclass(frozen=True)
class RuntimeSecrets:
    """Hot-reloaded credentials, notification channels, and daemon settings."""

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    fleet_notify_urls: str = ""
    gemini_paid_api_key: str = ""
    gemini_triage_model: str = "gemini-2.5-flash"
    fleet_port: int = 7788
    scan_interval_sec: int = 8
    debounce_sec: int = 10
    max_concurrency: int = 3
    fleet_proxy: str = ""
    fleet_auto_proxy_port: int = 1082
    fleet_privacy_mode: bool = False
    ui_lang: str = "zh"
    plan: str = "pro"
    subscription_monthly_usd: float = 19.99
    coding_model: str = ""
    routing_triage_model: str = ""
    mausbot_model: str = ""
    auto_calibrate_quotas: bool = True
    paseo_url: str = "http://127.0.0.1:6767"
    openmausbot_url: str = "http://127.0.0.1:8799"
    vps_ssh_alias: str = ""
    flow_monthly_credits: float = 1000.0
    colab_monthly_cu: float = 200.0
    paid_api_monthly_usd: float = 0.0
    paid_api_external_used_usd: float = 0.0
    deep_research_backend: str = "gpt-researcher"
    research_llm_provider: str = ""
    research_llm_model: str = ""
    research_search_api: str = "duckduckgo"
    router_enabled: bool = False
    autopilot_level: str = "suggest"
    router_weights: str = ""
    cost_caps: str = "per_task=0.50,total=3.00"
    profile_map: str = ""
    router_exclude_providers: str = "claude"
    # Phase B executor: dry-run unless FLEET_EXECUTOR_DRY_RUN=0 *and* the caller passes --run.
    executor_dry_run: bool = True
    kill_switch: bool = False
    verify_max_rounds: int = 3
    verify_timeout_sec: int = 600
    executor_keep_env: str = ""
    executor_max_agents: int = 8
    # v1.0 GA: real runs require an explicit enforced sandbox image.
    sandbox_required: bool = True
    sandbox_image: str = ""
    sandbox_paseo_host: str = ""
    sandbox_allowed_domains: str = ""
    sandbox_allowed_mcp: str = ""
    sandbox_allowed_plugins: str = ""
    sandbox_worktree_host_root: str = ""
    sandbox_worktree_container_root: str = ""
    approval_md_approve: bool = False

    @property
    def plan_label(self) -> str:
        return "Ultra" if self.plan.startswith("ultra") else "Pro"

    @property
    def plan_tier_label(self) -> str:
        if self.plan == "ultra":
            return "Ultra 20x"
        return {"pro": "Pro", "ultra5": "Ultra 5x", "ultra20": "Ultra 20x"}.get(self.plan, "Pro")

    @property
    def cloud_credit_preset(self) -> float:
        key = "ultra20" if self.plan == "ultra" else self.plan
        return PLAN_DEFAULTS.get(key, PLAN_DEFAULTS["pro"])["paid_api_monthly_usd"]

    @property
    def storage_tb(self) -> float:
        key = "ultra20" if self.plan == "ultra" else self.plan
        return PLAN_DEFAULTS.get(key, PLAN_DEFAULTS["pro"])["storage_tb"]

    @property
    def product_name(self) -> str:
        return "QuotaPilot"

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    def all_notify_urls(self) -> list[str]:
        """Return deduplicated Apprise notification URLs including derived Telegram channel."""
        urls: list[str] = []
        for token in self.fleet_notify_urls.replace(";", "\n").replace(",", "\n").splitlines():
            cleaned = token.strip()
            if cleaned and cleaned not in urls:
                urls.append(cleaned)
        if self.telegram_enabled:
            tg_url = f"tgram://{self.telegram_bot_token}/{self.telegram_chat_id}"
            if tg_url not in urls:
                urls.append(tg_url)
        return urls

    @property
    def notify_enabled(self) -> bool:
        return bool(self.all_notify_urls())

    @property
    def paid_api_enabled(self) -> bool:
        return bool(self.gemini_paid_api_key)


def load_secrets(secrets_path: Path = SECRETS_ENV_PATH) -> RuntimeSecrets:
    """Parse secrets.env safely without logging secret values."""
    raw: dict[str, str] = {}
    if secrets_path.exists():
        for line in secrets_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            raw[k.strip()] = v.strip().strip('"').strip("'")

    def _get(key: str, default: str = "") -> str:
        return raw.get(key) or os.environ.get(key, default)

    def _int(key: str, default: int) -> int:
        val = _get(key)
        try:
            return int(val) if val else default
        except ValueError:
            return default

    def _float(key: str, default: float) -> float:
        val = _get(key)
        try:
            return float(val) if val else default
        except ValueError:
            return default

    def _bool(key: str, default: bool = False) -> bool:
        val = _get(key).lower()
        if not val:
            return default
        return val in ("1", "true", "yes", "on")

    plan = _get("FLEET_PLAN", "pro").lower()
    if plan == "ultra":
        plan = "ultra20"  # Backward-compatible alias for the original 20x-oriented profile.
    if plan not in PLAN_DEFAULTS:
        plan = "pro"
    defaults = PLAN_DEFAULTS[plan]

    return RuntimeSecrets(
        telegram_bot_token=_get("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=_get("TELEGRAM_CHAT_ID"),
        fleet_notify_urls=_get("FLEET_NOTIFY_URLS"),
        gemini_paid_api_key=_get("GEMINI_PAID_API_KEY"),
        gemini_triage_model=_get("GEMINI_TRIAGE_MODEL", "gemini-2.5-flash") or "gemini-2.5-flash",
        fleet_port=_int("FLEET_PORT", 7788),
        scan_interval_sec=_int("FLEET_SCAN_INTERVAL_SEC", 8),
        debounce_sec=_int("FLEET_DEBOUNCE_SEC", 10),
        max_concurrency=_int("FLEET_MAX_CONCURRENCY", 3),
        fleet_proxy=_get("FLEET_PROXY"),
        fleet_auto_proxy_port=_int("FLEET_AUTO_PROXY_PORT", 1082),
        fleet_privacy_mode=_bool("FLEET_PRIVACY_MODE", False),
        ui_lang=(_get("FLEET_LANG", "zh").lower() if _get("FLEET_LANG", "zh").lower() in ("zh", "en") else "zh"),
        plan=plan,
        subscription_monthly_usd=_float("FLEET_SUBSCRIPTION_MONTHLY_USD", defaults["subscription_monthly_usd"]),
        coding_model=_get("FLEET_CODING_MODEL"),
        routing_triage_model=_get("FLEET_ROUTING_TRIAGE_MODEL"),
        mausbot_model=_get("FLEET_MAUSBOT_MODEL"),
        auto_calibrate_quotas=_bool("FLEET_AUTO_CALIBRATE", True),
        paseo_url=(_get("PASEO_URL") or "http://127.0.0.1:6767"),
        openmausbot_url=_get("OPENMAUSBOT_URL", "http://127.0.0.1:8799") or "http://127.0.0.1:8799",
        vps_ssh_alias=_get("VPS_SSH_ALIAS"),
        flow_monthly_credits=_float("FLOW_MONTHLY_CREDITS", defaults["flow_monthly_credits"]),
        colab_monthly_cu=_float("COLAB_MONTHLY_CU", defaults["colab_monthly_cu"]),
        paid_api_monthly_usd=_float("PAID_API_MONTHLY_USD", defaults["paid_api_monthly_usd"]),
        paid_api_external_used_usd=_float("PAID_API_EXTERNAL_USED_USD", 0.0),
        deep_research_backend=_get("FLEET_DEEP_RESEARCH_BACKEND", "gpt-researcher") or "gpt-researcher",
        research_llm_provider=_get("FLEET_RESEARCH_LLM_PROVIDER"),
        research_llm_model=_get("FLEET_RESEARCH_LLM_MODEL"),
        research_search_api=_get("FLEET_RESEARCH_SEARCH_API", "duckduckgo") or "duckduckgo",
        router_enabled=_bool("FLEET_ROUTER_ENABLED", False),
        autopilot_level=(_get("FLEET_AUTOPILOT_LEVEL", "suggest").lower() or "suggest"),
        router_weights=_get("FLEET_ROUTER_WEIGHTS"),
        cost_caps=_get("FLEET_COST_CAPS", "per_task=0.50,total=3.00") or "per_task=0.50,total=3.00",
        profile_map=_get("FLEET_PROFILE_MAP"),
        router_exclude_providers=_get("FLEET_ROUTER_EXCLUDE_PROVIDERS", "claude") or "claude",
        executor_dry_run=_bool("FLEET_EXECUTOR_DRY_RUN", True),
        kill_switch=_bool("FLEET_KILL_SWITCH", False),
        verify_max_rounds=max(1, _int("FLEET_VERIFY_MAX_ROUNDS", 3)),
        verify_timeout_sec=max(10, _int("FLEET_VERIFY_TIMEOUT_SEC", 600)),
        executor_keep_env=_get("FLEET_EXECUTOR_KEEP_ENV"),
        executor_max_agents=max(1, _int("FLEET_EXECUTOR_MAX_AGENTS", 8)),
        sandbox_required=_bool("FLEET_SANDBOX_REQUIRED", True),
        sandbox_image=_get("FLEET_SANDBOX_IMAGE"),
        sandbox_paseo_host=_get("FLEET_SANDBOX_PASEO_HOST"),
        sandbox_allowed_domains=_get("FLEET_SANDBOX_ALLOWED_DOMAINS"),
        sandbox_allowed_mcp=_get("FLEET_SANDBOX_ALLOWED_MCP"),
        sandbox_allowed_plugins=_get("FLEET_SANDBOX_ALLOWED_PLUGINS"),
        sandbox_worktree_host_root=_get("FLEET_SANDBOX_WORKTREE_HOST_ROOT"),
        sandbox_worktree_container_root=_get("FLEET_SANDBOX_WORKTREE_CONTAINER_ROOT"),
        approval_md_approve=_bool("FLEET_APPROVAL_MD_APPROVE", False),
    )


def save_settings_patch(updates: dict[str, str], secrets_path: Path = SECRETS_ENV_PATH) -> Path:
    """Safely update or append settings in secrets.env while preserving comments and untouched keys."""
    secrets_path.parent.mkdir(parents=True, exist_ok=True)
    existing_lines = (
        secrets_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if secrets_path.exists()
        else []
    )
    remaining = {k: str(v).strip() for k, v in updates.items()}
    new_lines: list[str] = []

    for line in existing_lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key, _ = line.split("=", 1)
        k_clean = key.strip()
        if k_clean in remaining:
            val = remaining.pop(k_clean)
            if val:
                new_lines.append(f"{k_clean}={val}")
            # If val is empty string for a non-secret calibration field, omit to reset to default
        else:
            new_lines.append(line)

    for k_clean, val in remaining.items():
        if val:
            new_lines.append(f"{k_clean}={val}")

    tmp = secrets_path.with_suffix(".tmp")
    tmp.write_text("\n".join(new_lines).rstrip() + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(secrets_path)
    os.chmod(secrets_path, 0o600)
    return secrets_path


def mask_email(email: str, privacy: bool = False) -> str:
    """Mask email when privacy mode is enabled for public demos/screenshots."""
    if not email or not privacy or "@" not in email:
        return email
    local, domain = email.split("@", 1)
    prefix = local[:1] if local else "*"
    return f"{prefix}***@{domain}"


def redact_path(path_str: str, privacy: bool = False) -> str:
    """Replace user home directory prefix with ~ when privacy mode is enabled."""
    if not privacy or not path_str:
        return path_str
    home_str = str(Path.home())
    if path_str.startswith(home_str):
        return "~" + path_str[len(home_str) :]
    return path_str
