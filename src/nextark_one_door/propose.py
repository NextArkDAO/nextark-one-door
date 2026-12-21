"""Hardware-aware 3-lane hybrid routing proposal generator (Step 2: Propose)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

from .assess import AssessmentReport


TIER_RECOMMENDATIONS: Dict[str, Dict[str, Any]] = {
    "light": {
        "local_default_model": "gemma4:e2b",
        "local_airlock_model": "gemma4:e2b",
        "max_context_tokens": 16384,
        "estimated_local_share_pct": 65,
        "summary": "Compact Apple Silicon / <16 GB RAM — great for fast local voice, summaries & private Airlock notes; burst heavy coding to cloud.",
    },
    "mid": {
        "local_default_model": "gemma4:e4b",
        "local_airlock_model": "gemma4:e4b",
        "max_context_tokens": 32768,
        "estimated_local_share_pct": 80,
        "summary": "16-31 GB unified/system RAM — comfortably runs 4B-9B local models at $0 for 80% of daily workflows + private Airlock.",
    },
    "pro": {
        "local_default_model": "qwen3-coder:14b",
        "local_airlock_model": "gemma4:e4b",
        "max_context_tokens": 32768,
        "estimated_local_share_pct": 88,
        "summary": "32-63 GB Pro class — handles nearly all daily agent loops, voice, summaries, and local coding at $0; cloud burst only for frontier tasks.",
    },
    "studio": {
        "local_default_model": "qwen3-coder:32b",
        "local_airlock_model": "gemma4:e4b",
        "max_context_tokens": 65536,
        "estimated_local_share_pct": 92,
        "summary": "64 GB+ Studio class — sovereign workstation grade; 90%+ of agent work stays local at $0 with optional frontier cloud burst.",
    },
}


@dataclass
class LaneSpec:
    name: str
    provider: str
    endpoint: str
    model: str
    allow_cloud_burst: bool
    purpose: str


@dataclass
class OneDoorProposal:
    proposal_id: str
    schema_version: str
    hardware_tier: str
    hardware_summary: str
    forever_brain_enabled: bool
    proxy_bind: str
    lanes: Dict[str, LaneSpec]
    estimated_local_share_pct: int
    estimated_monthly_savings_usd: float
    human_summary: str
    next_step: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _pick_local_backend(report: AssessmentReport, default_model: str) -> tuple[str, str, str]:
    """Choose the best already-running local runtime, or fall back to Apple Silicon MLX / Ollama."""
    for rt in report.local_runtimes:
        if rt.running and rt.endpoint:
            chosen = rt.models[0] if rt.models else default_model
            return rt.name, rt.endpoint, chosen
    for rt in report.local_runtimes:
        if rt.installed and rt.endpoint:
            return rt.name, rt.endpoint, default_model
    if report.hardware.is_apple_silicon:
        return "mlx", "http://127.0.0.1:8080/v1", default_model
    return "ollama", "http://127.0.0.1:11434/v1", default_model


def _pick_cloud_backend(report: AssessmentReport) -> tuple[str, str, str]:
    clouds = report.cloud_ecosystems_configured
    if clouds.get("google_gemini"):
        return (
            "google_gemini",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "gemini-2.5-pro",
        )
    if clouds.get("deepseek"):
        return ("deepseek", "https://api.deepseek.com/v1", "deepseek-reasoner")
    if clouds.get("openai"):
        return ("openai", "https://api.openai.com/v1", "gpt-5")
    if clouds.get("anthropic"):
        return ("anthropic", "https://api.anthropic.com/v1", "claude-sonnet-4")
    if clouds.get("openrouter"):
        return ("openrouter", "https://openrouter.ai/api/v1", "google/gemini-2.5-pro")
    # Default trusted-ecosystem recommendation even before keys are connected
    return (
        "google_gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-2.5-pro",
    )


def build_proposal(
    report: AssessmentReport,
    baseline_monthly_cloud_spend_usd: float = 120.0,
    proxy_port: int = 4040,
    prefer_local_endpoint: Optional[str] = None,
) -> OneDoorProposal:
    tier = report.hardware.tier
    rec = TIER_RECOMMENDATIONS.get(tier, TIER_RECOMMENDATIONS["mid"])
    local_provider, local_endpoint, local_model = _pick_local_backend(
        report, rec["local_default_model"]
    )
    if prefer_local_endpoint:
        local_endpoint = prefer_local_endpoint

    cloud_provider, cloud_endpoint, cloud_model = _pick_cloud_backend(report)

    lanes = {
        "airlock": LaneSpec(
            name="airlock",
            provider=local_provider,
            endpoint=local_endpoint,
            model=rec["local_airlock_model"],
            allow_cloud_burst=False,
            purpose="Hard-locked local-only lane for family/private/Sanctuary context. Fail-closed: NEVER bursts to cloud.",
        ),
        "local": LaneSpec(
            name="local",
            provider=local_provider,
            endpoint=local_endpoint,
            model=local_model,
            allow_cloud_burst=False,
            purpose="Default $0 local-weights lane for daily chat, summaries, voice, and routine agent tasks.",
        ),
        "cloud_burst": LaneSpec(
            name="cloud_burst",
            provider=cloud_provider,
            endpoint=cloud_endpoint,
            model=cloud_model,
            allow_cloud_burst=True,
            purpose="Optional frontier cloud burst for heavy multi-step coding or deep reasoning (explicitly opted in).",
        ),
    }

    local_pct = int(rec["estimated_local_share_pct"])
    est_savings = round(baseline_monthly_cloud_spend_usd * (local_pct / 100.0), 2)

    canonical = json.dumps(
        {
            "tier": tier,
            "lanes": {k: asdict(v) for k, v in lanes.items()},
            "proxy_port": proxy_port,
        },
        sort_keys=True,
    )
    proposal_id = "odp_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]

    hw_summary = (
        f"{report.hardware.chip_name} · {report.hardware.ram_gb:.0f} GB RAM · "
        f"{report.hardware.disk_free_gb:.0f} GB free ({tier.upper()} tier)"
    )

    return OneDoorProposal(
        proposal_id=proposal_id,
        schema_version="0.1",
        hardware_tier=tier,
        hardware_summary=hw_summary,
        forever_brain_enabled=True,
        proxy_bind=f"http://127.0.0.1:{proxy_port}/v1",
        lanes=lanes,
        estimated_local_share_pct=local_pct,
        estimated_monthly_savings_usd=est_savings,
        human_summary=(
            f"{rec['summary']} Route ~{local_pct}% of daily turns to $0 local weights "
            f"({local_provider}:{local_model}), hard-lock private context to Airlock, "
            f"burst heavy tasks to {cloud_provider}:{cloud_model}, and unify all memory in Forever Brain."
        ),
        next_step=f"Approve proposal {proposal_id} to write ~/.nextark/one-door/config.json and start your One-Door endpoint.",
    )
