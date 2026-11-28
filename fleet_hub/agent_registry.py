"""Paseo-backed agent capability registry for Phase A routing.

Capability is modelled as **model × harness**, never just model: the same model
can score very differently depending on the Paseo provider (harness) that runs
it.  The registry reads:

- ``paseo host ls --json`` (discover additional capability sources)
- ``paseo provider ls --json``       (list_providers)
- ``paseo provider models <p> --json`` (list_models)
- profile documents with "When to use" notes (list_profiles; CLI support varies,
  so profile JSON can be injected or dropped at ``~/.paseo/profiles.json``)

It degrades to a built-in prior catalog when Paseo is not installed, so
``pro plan`` and ``POST /api/plan`` still work offline.  Prices are planning
estimates (USD per 1M tokens) used by the RealCost formula; they are not a
billing source of truth.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterable

from .config import RuntimeSecrets, load_secrets, resolve_tool_bin, scrub_env, wrap_cmd
from .taskgraph import TASK_TYPES

Runner = Callable[[list[str]], Any]
_CATALOG_CACHE: dict[str, Any] = {"ts": 0.0, "catalog": None}
CATALOG_TTL_SEC = 300.0


@dataclass(frozen=True)
class Price:
    """USD per 1M tokens: cache write / cache read / output."""

    write_per_mtok: float
    read_per_mtok: float
    output_per_mtok: float

    def to_dict(self) -> dict[str, float]:
        return {
            "write_per_mtok": self.write_per_mtok,
            "read_per_mtok": self.read_per_mtok,
            "output_per_mtok": self.output_per_mtok,
        }


@dataclass
class Capability:
    provider: str
    model: str
    harness: str
    label: str
    fit: dict[str, float]
    speed: float
    reasoning: float
    context_window: int
    prices: Price
    pool: str
    research_safe: bool
    supports_high_risk: bool = True
    profile: str = ""
    notes: str = ""
    source: str = "priors"
    host_id: str = ""

    def fit_for(self, task_type: str) -> float:
        return float(self.fit.get(task_type, self.fit.get("implement", 0.6)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "harness": self.harness,
            "label": self.label,
            "fit": {k: round(v, 4) for k, v in self.fit.items()},
            "speed": round(self.speed, 4),
            "reasoning": round(self.reasoning, 4),
            "context_window": self.context_window,
            "prices": self.prices.to_dict(),
            "pool": self.pool,
            "research_safe": self.research_safe,
            "supports_high_risk": self.supports_high_risk,
            "profile": self.profile,
            "notes": self.notes,
            "source": self.source,
            "host_id": self.host_id,
        }


@dataclass
class PaseoCatalog:
    providers: list[dict[str, Any]] = field(default_factory=list)
    models: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    profiles: list[dict[str, Any]] = field(default_factory=list)
    source: str = "paseo"
    warnings: list[str] = field(default_factory=list)
    hosts: list[dict[str, Any]] = field(default_factory=list)
    remote_catalogs: dict[str, PaseoCatalog] = field(default_factory=dict)


@dataclass
class CapabilityMatrix:
    capabilities: list[Capability]
    source: str = "priors"
    warnings: list[str] = field(default_factory=list)
    feedback: dict[tuple[str, str, str], float] = field(default_factory=dict)

    def find(self, provider: str, model: str, harness: str = "") -> Capability | None:
        for cap in self.capabilities:
            if cap.provider == provider and cap.model == model and (not harness or cap.harness == harness):
                return cap
        return None

    def fit_for(self, cap: Capability, task_type: str, difficulty: int = 3) -> float:
        base = cap.fit_for(task_type)
        # Stronger reasoning deserves a small boost on harder nodes; weak
        # reasoning pays a small penalty.
        difficulty_adj = 0.05 * cap.reasoning * (int(difficulty) - 3)
        hist = float(self.feedback.get((task_type, cap.model, cap.harness), 0.0) or 0.0)
        return max(0.0, min(1.0, base + difficulty_adj + max(-0.25, min(0.25, hist))))

    def as_matrix(self, difficulty: int = 3) -> dict[str, dict[str, dict[str, float]]]:
        """Return ``{task_type: {model: {harness: fit}}}`` (the Phase A key shape)."""
        out: dict[str, dict[str, dict[str, float]]] = {}
        for task_type in TASK_TYPES:
            for cap in self.capabilities:
                out.setdefault(task_type, {}).setdefault(cap.model, {})[cap.harness] = round(
                    self.fit_for(cap, task_type, difficulty), 4
                )
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "warnings": list(self.warnings),
            "capabilities": [c.to_dict() for c in self.capabilities],
            "matrix": self.as_matrix(),
        }


# ---------------------------------------------------------------------------
# Priors: deliberately explainable, model-family based.
# ---------------------------------------------------------------------------

def _fit_map(**overrides: float) -> dict[str, float]:
    base = {t: 0.7 for t in TASK_TYPES}
    base.update(overrides)
    return base


_FAMILY_FITS: dict[str, dict[str, float]] = {
    "anthropic_frontier": _fit_map(
        research=0.86, spec=0.94, implement=0.9, test=0.84, review=0.95,
        security_review=0.95, docs=0.8, refactor=0.94, infra=0.82, data=0.82,
        analysis=0.94, bugfix=0.93,
    ),
    "anthropic_balanced": _fit_map(
        research=0.8, spec=0.85, implement=0.9, test=0.88, review=0.87,
        security_review=0.84, docs=0.84, refactor=0.87, infra=0.78, data=0.8,
        analysis=0.87, bugfix=0.89,
    ),
    "anthropic_fast": _fit_map(
        research=0.62, spec=0.7, implement=0.65, test=0.75, review=0.62,
        security_review=0.55, docs=0.86, refactor=0.62, infra=0.6, data=0.7,
        analysis=0.7, bugfix=0.68,
    ),
    "codex_frontier": _fit_map(
        research=0.8, spec=0.9, implement=0.95, test=0.9, review=0.9,
        security_review=0.86, docs=0.8, refactor=0.92, infra=0.88, data=0.86,
        analysis=0.9, bugfix=0.94,
    ),
    "codex_balanced": _fit_map(
        research=0.72, spec=0.84, implement=0.9, test=0.86, review=0.84,
        security_review=0.8, docs=0.8, refactor=0.86, infra=0.8, data=0.84,
        analysis=0.84, bugfix=0.89,
    ),
    "codex_fast": _fit_map(
        research=0.6, spec=0.72, implement=0.72, test=0.78, review=0.66,
        security_review=0.58, docs=0.84, refactor=0.66, infra=0.62, data=0.72,
        analysis=0.76, bugfix=0.76,
    ),
    "gemini_frontier": _fit_map(
        research=0.9, spec=0.88, implement=0.86, test=0.82, review=0.85,
        security_review=0.8, docs=0.84, refactor=0.86, infra=0.84, data=0.9,
        analysis=0.92, bugfix=0.84,
    ),
    "gemini_balanced": _fit_map(
        research=0.84, spec=0.84, implement=0.84, test=0.8, review=0.82,
        security_review=0.76, docs=0.82, refactor=0.82, infra=0.8, data=0.86,
        analysis=0.88, bugfix=0.82,
    ),
    "gemini_fast": _fit_map(
        research=0.72, spec=0.76, implement=0.74, test=0.8, review=0.7,
        security_review=0.62, docs=0.85, refactor=0.72, infra=0.68, data=0.78,
        analysis=0.82, bugfix=0.74,
    ),
    "generic_balanced": _fit_map(),
}

_FAMILY_ATTRS: dict[str, dict[str, Any]] = {
    "anthropic_frontier": {"speed": 0.55, "reasoning": 0.98, "price": Price(15.0, 1.5, 75.0)},
    "anthropic_balanced": {"speed": 0.78, "reasoning": 0.85, "price": Price(3.0, 0.3, 15.0)},
    "anthropic_fast": {"speed": 0.96, "reasoning": 0.55, "price": Price(1.0, 0.1, 5.0)},
    "codex_frontier": {"speed": 0.62, "reasoning": 0.96, "price": Price(10.0, 1.0, 40.0)},
    "codex_balanced": {"speed": 0.82, "reasoning": 0.85, "price": Price(2.5, 0.25, 10.0)},
    "codex_fast": {"speed": 0.95, "reasoning": 0.6, "price": Price(0.5, 0.05, 2.0)},
    "gemini_frontier": {"speed": 0.72, "reasoning": 0.9, "price": Price(2.5, 0.25, 15.0)},
    "gemini_balanced": {"speed": 0.82, "reasoning": 0.82, "price": Price(1.25, 0.125, 10.0)},
    "gemini_fast": {"speed": 0.92, "reasoning": 0.6, "price": Price(0.3, 0.03, 1.2)},
    "generic_balanced": {"speed": 0.75, "reasoning": 0.7, "price": Price(1.0, 0.1, 4.0)},
}

_NOTE_TERMS: dict[str, tuple[str, ...]] = {
    "research": ("research", "调研", "survey"),
    "security_review": ("security", "安全", "audit", "审计", "threat"),
    "review": ("review", "评审", "复核", "critique"),
    "implement": ("implement", "coding", "代码", "feature", "开发", "实现"),
    "test": ("test", "测试", "qa", "coverage"),
    "docs": ("docs", "documentation", "文档", "readme"),
    "refactor": ("refactor", "重构", "cleanup"),
    "infra": ("infra", "deploy", "部署", "docker", "ci/cd"),
    "data": ("data", "数据", "etl", "sql"),
    "analysis": ("analysis", "analyze", "分析", "architecture", "架构"),
    "spec": ("spec", "plan", "规格", "设计"),
    "bugfix": ("bug", "fix", "修复", "debug"),
}


def _family(provider: str, model_id: str) -> str:
    pid = (provider or "").lower()
    mid = (model_id or "").lower()
    if pid == "antigravity":
        if "claude" in mid:
            if "opus" in mid or "fable" in mid:
                return "anthropic_frontier"
            if "haiku" in mid:
                return "anthropic_fast"
            return "anthropic_balanced"
        if "hydrogen" in mid or "flash" in mid:
            return "gemini_fast"
        if "carbon" in mid or "argon" in mid or "orchestrator" in mid:
            return "gemini_balanced"
        return "gemini_frontier"
    if pid == "claude":
        if "opus" in mid or "fable" in mid:
            return "anthropic_frontier"
        if "haiku" in mid:
            return "anthropic_fast"
        return "anthropic_balanced"
    if pid == "codex":
        if "astra" in mid or "terra" in mid:
            return "codex_frontier"
        if "luna" in mid or "mini" in mid or "flash" in mid:
            return "codex_fast"
        return "codex_balanced"
    if any(k in mid for k in ("flash", "mini", "haiku")):
        return "codex_fast"
    return "generic_balanced"


def _context_window(provider: str, model_id: str, meta: dict[str, Any]) -> int:
    explicit = meta.get("contextWindowMaxTokens") or meta.get("context_window") or meta.get("contextWindow")
    try:
        if explicit:
            return int(explicit)
    except (TypeError, ValueError):
        pass
    mid = (model_id or "").lower()
    if "[1m]" in mid:
        return 1_000_000
    if provider == "codex":
        return 400_000
    if provider == "antigravity" and "claude" not in mid:
        return 1_000_000
    if any(k in mid for k in ("5-5", "5.5", "5-2", "5.2", "fable-5")):
        return 1_000_000
    if "gemini" in mid:
        return 1_000_000
    return 200_000


def _pool_for(provider: str, model_id: str, notes: str = "") -> str:
    low_notes = (notes or "").lower()
    if any(k in low_notes for k in ("local", "本地", "ollama", "llama.cpp")):
        return "local"
    if provider == "antigravity":
        return "agy_claude_5h" if "claude" in (model_id or "").lower() else "agy_gemini_weekly"
    return "external"


def _research_safe(provider: str, model_id: str, pool: str) -> bool:
    # Hard project constraint: never burn Google compute on research.
    if provider == "antigravity" or pool.startswith("agy_"):
        return False
    if "gemini" in (model_id or "").lower():
        return False
    return True


def _provider_available(provider: dict[str, Any]) -> bool:
    status = str(provider.get("status") or "available").lower()
    if status not in ("available", "ready", "ok"):
        return False
    enabled = provider.get("enabled", True)
    if isinstance(enabled, bool):
        return enabled
    return str(enabled).strip().lower() not in ("disabled", "false", "0", "no")


def _profile_notes(profile: dict[str, Any]) -> str:
    for key in ("notes", "when_to_use", "whenToUse", "usage", "description", "desc"):
        value = profile.get(key)
        if value:
            return str(value)
    return ""


def _note_has(notes_low: str, term: str) -> bool:
    """Substring match; short ASCII terms (``qa``, ``sql``, ``etl``) need word boundaries."""
    if term.isascii() and term.isalpha() and len(term) <= 3:
        return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", notes_low) is not None
    return term in notes_low


def _apply_notes(fit: dict[str, float], notes: str) -> dict[str, float]:
    notes_low = (notes or "").lower()
    if not notes_low:
        return fit
    if any(k in notes_low for k in ("do not use", "不要用", "不适合", "avoid")):
        # A negative note is treated as "no boost" rather than a hard exclusion;
        # the profile is still a human hint, not a machine-verifiable claim.
        return fit
    boosted = dict(fit)
    for task_type, terms in _NOTE_TERMS.items():
        if any(_note_has(notes_low, term) for term in terms):
            boosted[task_type] = min(0.99, boosted.get(task_type, 0.7) + 0.08)
    return boosted


def _caps_for_models(
    provider: str,
    models: list[dict[str, Any]],
    *,
    source: str = "paseo",
    profile_map: dict[tuple[str, str], list[dict[str, Any]]] | None = None,
) -> list[Capability]:
    caps: list[Capability] = []
    for model in models:
        if not isinstance(model, dict):
            continue
        model_id = str(model.get("id") or model.get("model") or "").strip()
        if not model_id:
            continue
        family = _family(provider, model_id)
        attrs = _FAMILY_ATTRS[family]
        notes = " ".join(
            str(model.get(k) or "") for k in ("description", "notes", "when_to_use", "whenToUse")
        ).strip()
        profile_notes = ""
        profile_name = ""
        for prof in (profile_map or {}).get((provider, model_id), []):
            p_notes = _profile_notes(prof)
            if p_notes:
                profile_notes = f"{profile_notes} {p_notes}".strip()
                profile_name = str(prof.get("name") or prof.get("id") or profile_name)
        fit = _apply_notes(dict(_FAMILY_FITS[family]), f"{notes} {profile_notes}")
        pool = _pool_for(provider, model_id, profile_notes or notes)
        caps.append(
            Capability(
                provider=provider,
                model=model_id,
                harness=provider,
                label=str(model.get("model") or model.get("label") or model_id),
                fit=fit,
                speed=float(attrs["speed"]),
                reasoning=float(attrs["reasoning"]),
                context_window=_context_window(provider, model_id, model),
                prices=attrs["price"],
                pool=pool,
                research_safe=_research_safe(provider, model_id, pool),
                supports_high_risk=provider in ("claude", "codex", "antigravity", "pi", "opencode", "copilot"),
                profile=profile_name,
                notes=profile_notes or notes,
                source=source,
            )
        )
    return caps


def build_capability_matrix(
    catalog: PaseoCatalog | None = None,
    *,
    feedback: dict[tuple[str, str, str], float] | None = None,
    exclude_providers: Iterable[str] | None = None,
) -> CapabilityMatrix:
    """Build the ``(task_type, model, harness)`` matrix from a Paseo catalog.

    ``exclude_providers`` removes whole providers from the routable pool (e.g. a
    ``claude`` provider that is actually a tunnel to a non-Claude backend). Excluded
    providers yield no capabilities, so routing can never select them.
    """
    catalog = catalog or fallback_catalog()
    excluded = {str(p).strip().lower() for p in (exclude_providers or []) if str(p).strip()}
    profile_map: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for prof in catalog.profiles:
        if not isinstance(prof, dict):
            continue
        provider = str(prof.get("provider") or "").strip()
        model = str(prof.get("model") or prof.get("modelId") or "").strip()
        if provider and model:
            profile_map.setdefault((provider, model), []).append(prof)

    caps: list[Capability] = []
    known_provider_ids: set[str] = set()
    for provider in catalog.providers:
        if not isinstance(provider, dict) or not _provider_available(provider):
            continue
        pid = str(provider.get("provider") or provider.get("id") or "").strip()
        if not pid:
            continue
        if pid.strip().lower() in excluded:
            continue
        known_provider_ids.add(pid)
        models = catalog.models.get(pid) or []
        if not models:
            models = [{"id": f"{pid}-default", "model": str(provider.get("label") or pid)}]
        caps.extend(_caps_for_models(pid, models, source=catalog.source, profile_map=profile_map))

    # Profiles that name a provider/model not present in list_models still
    # contribute a capability (a human explicitly configured it).
    for (provider, model), profs in profile_map.items():
        if provider not in known_provider_ids:
            continue
        if any(c.provider == provider and c.model == model for c in caps):
            continue
        notes = " ".join(_profile_notes(p) for p in profs)
        caps.extend(_caps_for_models(provider, [{"id": model, "model": model, "description": notes}], source=catalog.source))

    for host_id, remote in catalog.remote_catalogs.items():
        remote_matrix = build_capability_matrix(remote, exclude_providers=excluded)
        caps.extend(replace(cap, host_id=host_id) for cap in remote_matrix.capabilities)

    # Prefer the local capability for identical provider/model pairs.
    seen: set[tuple[str, str, str]] = set()
    unique: list[Capability] = []
    warnings = list(catalog.warnings)
    if excluded:
        warnings.append("已按 FLEET_ROUTER_EXCLUDE_PROVIDERS 排除 provider：" + ", ".join(sorted(excluded)))
    for cap in caps:
        key = (cap.harness, cap.model, cap.provider)
        if key in seen:
            continue
        seen.add(key)
        unique.append(cap)
    unique.sort(key=lambda c: (c.provider, c.model))
    if not unique:
        warnings.append("Paseo 未返回可用 provider/model，能力矩阵为空。")
    return CapabilityMatrix(
        capabilities=unique,
        source=catalog.source,
        warnings=warnings,
        feedback=dict(feedback or {}),
    )


# ---------------------------------------------------------------------------
# Paseo catalog loading
# ---------------------------------------------------------------------------

def _default_runner(paseo_bin: Path | None, timeout: float, proxy: str, *, discovered: bool = False) -> Runner:
    env = scrub_env(os.environ)
    if discovered:
        env.pop("PASEO_PASSWORD", None)
    if proxy:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            env[key] = proxy
        bypass = ",".join(filter(None, (env.get("NO_PROXY") or env.get("no_proxy"), "localhost", "127.0.0.1", "::1")))
        env["NO_PROXY"] = env["no_proxy"] = bypass

    def run(args: list[str]) -> Any:
        binary = str(paseo_bin) if paseo_bin else "paseo"
        try:
            proc = subprocess.run(
                wrap_cmd([binary, *args]),
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
        except (subprocess.SubprocessError, OSError):
            return None
        if proc.returncode:
            return None
        output = (proc.stdout or "").strip()
        if not output:
            return None
        indexes = [i for i in (output.find("["), output.find("{")) if i >= 0]
        if not indexes:
            return None
        try:
            return json.loads(output[min(indexes):])
        except json.JSONDecodeError:
            return None

    return run


def _load_profile_documents() -> list[dict[str, Any]]:
    candidates: list[Path] = []
    env_val = os.environ.get("FLEET_PASEO_PROFILES_JSON", "").strip()
    if env_val:
        path = Path(env_val).expanduser()
        if path.exists():
            candidates.append(path)
    home_profile = Path.home() / ".paseo" / "profiles.json"
    if home_profile.exists():
        candidates.append(home_profile)

    docs: list[dict[str, Any]] = []
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and isinstance(data.get("profiles"), list):
            docs.extend([p for p in data["profiles"] if isinstance(p, dict)])
        elif isinstance(data, list):
            docs.extend([p for p in data if isinstance(p, dict)])

    if env_val and not candidates:
        # Allow inline JSON for tests / power users.
        try:
            data = json.loads(env_val)
            if isinstance(data, dict) and isinstance(data.get("profiles"), list):
                docs.extend([p for p in data["profiles"] if isinstance(p, dict)])
            elif isinstance(data, list):
                docs.extend([p for p in data if isinstance(p, dict)])
        except json.JSONDecodeError:
            pass
    return docs


def _as_list(payload: Any, key: str) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        payload = payload.get(key)
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


def _host_id(item: dict[str, Any]) -> str:
    for key in ("registrationId", "serverId"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _host_endpoint(item: dict[str, Any]) -> str:
    if str(item.get("enabled", True)).lower() in {"false", "disabled", "0", "no"}:
        return ""
    if str(item.get("status", "online")).lower() not in {"online", "ready", "available"}:
        return ""
    metadata = item.get("metadata")
    configured = metadata.get("quotapilot_endpoint") if isinstance(metadata, dict) else None
    endpoint = configured or item.get("targetDescription")
    if not isinstance(endpoint, str):
        return ""
    authority = r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*|\[[A-Fa-f0-9:.]+\])"
    ssh = re.fullmatch(rf"(ssh://{authority}(?::[0-9]{{1,5}})?) \(daemon port ([0-9]{{1,5}})\)", endpoint)
    if ssh:
        return f"{ssh[1]}?daemonPort={ssh[2]}"
    direct = (
        rf"tcp://{authority}:[0-9]{{1,5}}(?:\?ssl=true)?",
        rf"wss://{authority}(?::[0-9]{{1,5}})?",
        rf"ssh://(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?{authority}"
        r"(?::[0-9]{1,5})?(?:\?daemonPort=[0-9]{1,5})?",
    )
    if any(re.fullmatch(pattern, endpoint) for pattern in direct):
        return endpoint
    return ""


def _read_capability_catalog(
    run: Runner, profiles: list[dict[str, Any]], *, remote: bool = False
) -> PaseoCatalog | None:
    providers = _as_list(run(["provider", "ls", "--json"]), "providers")
    warnings = []
    models = {}
    for provider in providers:
        pid = provider.get("provider") or provider.get("id")
        if not isinstance(pid, str) or not pid.strip() or not _provider_available(provider):
            continue
        pid = pid.strip()
        provider_models = _as_list(run(["provider", "models", pid, "--json"]), "models")
        if provider_models or not remote:
            models[pid] = provider_models
        if not provider_models and not remote:
            warnings.append(f"paseo provider models {pid} 无返回，使用该 provider 的默认先验。")
    if not models:
        return None
    if remote:
        providers = [provider for provider in providers if _provider_available(provider)
                     and str(provider.get("provider") or provider.get("id")).strip() in models]
    if not profiles and not remote:
        warnings.append("未发现 Paseo profiles/When-to-use notes；能力矩阵仅用模型先验。")
    return PaseoCatalog(providers=providers, models=models, profiles=profiles, warnings=warnings)


def invalidate_catalog_cache() -> None:
    _CATALOG_CACHE["ts"] = 0.0
    _CATALOG_CACHE["catalog"] = None


def load_paseo_catalog(
    secrets: RuntimeSecrets | None = None,
    *,
    paseo_bin: Path | None = None,
    runner: Runner | None = None,
    profiles: list[dict[str, Any]] | None = None,
    use_cache: bool = True,
    timeout: float = 6.0,
    host: str | None = None,
) -> PaseoCatalog:
    """Load local capabilities and probe online hosts with usable direct endpoints.

    A saved host may set metadata ``quotapilot_endpoint`` when its display address
    omits connection details (e.g. SSH user or TCP TLS). Relay-only summaries
    remain visible in ``hosts``; they cannot supply a standalone CLI endpoint.
    """
    proxy = (secrets or load_secrets()).fleet_proxy
    cache_key = (host, paseo_bin, proxy, os.environ.get("PASEO_HOST"))

    use_cache = use_cache and runner is None and profiles is None
    if use_cache and _CATALOG_CACHE.get("key") == cache_key:
        cached = _CATALOG_CACHE.get("catalog")
        if isinstance(cached, PaseoCatalog) and (time.time() - float(_CATALOG_CACHE.get("ts") or 0.0)) < CATALOG_TTL_SEC:
            return cached

    binary = paseo_bin
    if binary is None:
        binary = resolve_tool_bin("paseo")
    binary_ok = binary is not None and Path(binary).exists()
    if runner is None and not binary_ok:
        warnings = ["未找到 paseo CLI，使用内置能力先验（offline fallback）。"]
        catalog = fallback_catalog(warnings=warnings)
        return catalog

    invoke = runner or _default_runner(binary, timeout, proxy)

    def run(args: list[str]) -> Any:
        return invoke([*args, "--host", host] if host else args)

    host_rows = _as_list(run(["host", "ls", "--json"]), "hosts")
    hosts = [
        {key: item[key] for key in ("registrationId", "serverId", "label", "enabled", "status")
         if isinstance(item.get(key), (str, bool))}
        for item in host_rows if _host_id(item)
    ]
    profile_docs = profiles if profiles is not None else ([] if host else _load_profile_documents())
    catalog = _read_capability_catalog(run, profile_docs)
    if catalog is None:
        catalog = fallback_catalog(warnings=["Paseo provider 不可用，使用内置能力先验。"])

    if not host:
        remote_invoke = runner or _default_runner(binary, timeout, proxy, discovered=True)
        for item in host_rows:
            host_id = _host_id(item)
            endpoint = _host_endpoint(item)
            if not host_id or not endpoint or host_id in catalog.remote_catalogs:
                continue

            def remote_run(args: list[str]) -> Any:
                return remote_invoke([*args, "--host", endpoint])

            remote = _read_capability_catalog(remote_run, [], remote=True)
            if remote is None:
                catalog.warnings.append(f"Paseo host {host_id} 的能力目录不可用。")
            else:
                catalog.remote_catalogs[host_id] = remote
    catalog.hosts = hosts
    if use_cache:
        _CATALOG_CACHE.update({"ts": time.time(), "catalog": catalog, "key": cache_key})
    return catalog


# ---------------------------------------------------------------------------
# Offline fallback catalog
# ---------------------------------------------------------------------------

_FALLBACK_PROVIDERS: list[dict[str, Any]] = [
    {"provider": "claude", "label": "Claude", "status": "available", "enabled": "Enabled"},
    {"provider": "codex", "label": "Codex", "status": "available", "enabled": "Enabled"},
    {"provider": "antigravity", "label": "Antigravity", "status": "available", "enabled": "Enabled"},
    {"provider": "pi", "label": "Pi", "status": "available", "enabled": "Enabled"},
]

_FALLBACK_MODELS: dict[str, list[dict[str, Any]]] = {
    "claude": [
        {"id": "claude-opus-5-5", "model": "Opus 5.5", "description": "Frontier reasoning and long-horizon coding."},
        {"id": "claude-sonnet-5-5", "model": "Sonnet 5.5", "description": "Best everyday coding and review balance."},
        {"id": "claude-haiku-5-5", "model": "Haiku 5.5", "description": "Fast, cheap triage and docs."},
    ],
    "codex": [
        {"id": "gpt-6.2-astra", "model": "GPT-6.2-Astra", "description": "Most capable for complex coding and professional work."},
        {"id": "gpt-6.2-sol", "model": "GPT-6.2-Sol", "description": "Fast, go-to model for coding and everyday work."},
        {"id": "gpt-6-luna", "model": "GPT-6-Luna", "description": "Fast and affordable model for easier tasks."},
    ],
    "antigravity": [
        {"id": "gemini-4-neon", "model": "Gemini 4 Neon", "description": "Long-context analysis and architecture."},
        {"id": "gemini-4-carbon", "model": "Gemini 4 Carbon", "description": "Balanced Gemini coding."},
        {"id": "gemini-4-hydrogen", "model": "Gemini 4 Hydrogen", "description": "Fast, lightweight triage."},
        {"id": "claude-opus-5-5", "model": "Claude Opus 5.5", "description": "Claude via Antigravity 5h pool."},
        {"id": "claude-sonnet-5-5", "model": "Claude Sonnet 5.5", "description": "Claude via Antigravity 5h pool."},
    ],
    "pi": [
        {"id": "pi-default", "model": "Pi default", "description": "Minimal terminal agent; own provider keys."},
    ],
}


def fallback_catalog(warnings: list[str] | None = None) -> PaseoCatalog:
    """Built-in catalog mirroring the common local Paseo setup."""
    return PaseoCatalog(
        providers=[dict(p) for p in _FALLBACK_PROVIDERS],
        models={pid: [dict(m) for m in models] for pid, models in _FALLBACK_MODELS.items()},
        profiles=[],
        source="fallback",
        warnings=list(warnings or ["使用内置能力先验（Paseo offline fallback）。"]),
    )
