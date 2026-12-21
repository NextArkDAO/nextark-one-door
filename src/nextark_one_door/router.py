"""Hardware-aware 3-lane hybrid router & OpenAI-compatible local proxy.

Lanes:
  1. airlock     -> HARD-LOCKED local-only. Fail-closed: NEVER bursts to cloud.
  2. local       -> Default $0 local weights lane.
  3. cloud_burst -> Optional frontier cloud burst (never allowed for Airlock turns).

Also logs lightweight local routing receipts + estimated $ saved vs cloud.
"""

from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .approve import DEFAULT_STATE_DIR, load_approved_config
from .memory import ForeverBrainBridge

RouteAdvisorFn = Callable[[str, str], Optional[Dict[str, Any]]]

AIRLOCK_KEYWORDS = (
    "sanctuary",
    "private vault",
    "swinton_family",
    "tax return",
    "social security",
    "medical record",
    "bank account",
    "seed phrase",
    "private key",
)

BURST_HINTS = (
    "architect",
    "refactor entire",
    "multi-file",
    "formal proof",
    "deep research",
)

PROVIDER_ENV_KEYS = {
    "google_gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
}


@dataclass
class RouteDecision:
    lane: str
    provider: str
    endpoint: str
    model: str
    airlock_locked: bool
    reason: str
    estimated_saved_usd: float
    classifier: str = "heuristic"
    confidence: float = 1.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _extract_prompt_text(payload: Dict[str, Any]) -> str:
    msgs = payload.get("messages")
    if not isinstance(msgs, list):
        return str(payload.get("prompt") or "")
    parts: List[str] = []
    for m in msgs:
        if isinstance(m, dict):
            content = m.get("content")
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and isinstance(item.get("text"), str):
                        parts.append(item["text"])
    return "\n".join(parts)


def decide_route(
    config: Dict[str, Any],
    payload: Dict[str, Any],
    headers: Optional[Dict[str, str]] = None,
    *,
    advisor: Optional[RouteAdvisorFn] = None,
) -> RouteDecision:
    """Pure, deterministic 3-lane routing decision with fail-closed Airlock.

    Optional typed System-One advisor (e.g. Jev or local 4B classifier) operates
    as a ONE-WAY safety ratchet:
      - Can UPGRADE gray-area private prompts to `airlock` (even if cloud burst
        was requested).
      - Can NEVER downgrade a hard-locked Airlock prompt to `cloud_burst`.
      - Fails gracefully back to deterministic heuristic routing on error.
    """
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    lanes = config.get("lanes", {})
    req_model = str(payload.get("model") or "").strip().lower()
    prompt_text = _extract_prompt_text(payload)
    low_text = prompt_text.lower()

    # 1. Fail-closed Airlock check FIRST — overrides any cloud_burst request or advisor
    airlock_header = hdrs.get("x-nextark-airlock", "").strip().lower() in ("1", "true", "yes", "on")
    airlock_model = req_model in ("one-door/airlock", "airlock")
    airlock_keyword = next((kw for kw in AIRLOCK_KEYWORDS if kw in low_text), None)

    if airlock_header or airlock_model or airlock_keyword is not None:
        lane_cfg = lanes.get("airlock") or lanes.get("local") or {}
        reason = (
            f"Airlock hard-locked (keyword '{airlock_keyword}')"
            if airlock_keyword
            else "Airlock hard-locked by explicit header/model alias"
        )
        return RouteDecision(
            lane="airlock",
            provider=str(lane_cfg.get("provider", "local")),
            endpoint=str(lane_cfg.get("endpoint", "http://127.0.0.1:11434/v1")),
            model=str(lane_cfg.get("model", "gemma4:e4b")),
            airlock_locked=True,
            reason=reason,
            estimated_saved_usd=0.015,
            classifier="heuristic",
            confidence=1.0,
        )

    # 1b. Optional typed System-One advisor (Jev / local 4B) — one-way Airlock upgrade ratchet
    advice: Optional[Dict[str, Any]] = None
    if advisor is not None:
        try:
            raw_advice = advisor(prompt_text, req_model)
            if isinstance(raw_advice, dict):
                advice = raw_advice
        except Exception:
            advice = None

    if advice and str(advice.get("lane", "")).strip().lower() == "airlock":
        lane_cfg = lanes.get("airlock") or lanes.get("local") or {}
        clf = str(advice.get("classifier") or "jev")
        conf = float(advice.get("confidence", 0.9))
        why = str(advice.get("reason") or f"Upgraded to Airlock by {clf} typed classifier")
        return RouteDecision(
            lane="airlock",
            provider=str(lane_cfg.get("provider", "local")),
            endpoint=str(lane_cfg.get("endpoint", "http://127.0.0.1:11434/v1")),
            model=str(lane_cfg.get("model", "gemma4:e4b")),
            airlock_locked=True,
            reason=why,
            estimated_saved_usd=0.015,
            classifier=clf,
            confidence=conf,
        )

    # 2. Explicit Cloud Burst lane (only when NOT Airlock-locked)
    req_lane_hdr = hdrs.get("x-nextark-lane", "").strip().lower()
    explicit_burst = (
        req_model in ("one-door/cloud", "one-door/burst", "cloud_burst")
        or req_lane_hdr in ("cloud", "cloud_burst", "burst")
        or (
            len(prompt_text) > 12000
            and any(h in low_text for h in BURST_HINTS)
        )
    )
    advisor_burst = bool(
        advice
        and str(advice.get("lane", "")).strip().lower() == "cloud_burst"
        and float(advice.get("confidence", 0.0)) >= 0.75
    )
    if (explicit_burst or advisor_burst) and "cloud_burst" in lanes:
        lane_cfg = lanes["cloud_burst"]
        clf = str(advice.get("classifier") or "jev") if (advisor_burst and not explicit_burst and advice) else "heuristic"
        conf = float(advice.get("confidence", 0.85)) if (advisor_burst and not explicit_burst and advice) else 1.0
        why = (
            str(advice.get("reason") or f"Routed to cloud burst by {clf} typed classifier")
            if (advisor_burst and not explicit_burst and advice)
            else "Routed to optional frontier cloud burst lane"
        )
        return RouteDecision(
            lane="cloud_burst",
            provider=str(lane_cfg.get("provider", "google_gemini")),
            endpoint=str(lane_cfg.get("endpoint", "")),
            model=str(lane_cfg.get("model", "gemini-2.5-pro")),
            airlock_locked=False,
            reason=why,
            estimated_saved_usd=0.0,
            classifier=clf,
            confidence=conf,
        )

    # 3. Default $0 Local Weights lane
    lane_cfg = lanes.get("local") or {}
    return RouteDecision(
        lane="local",
        provider=str(lane_cfg.get("provider", "local")),
        endpoint=str(lane_cfg.get("endpoint", "http://127.0.0.1:11434/v1")),
        model=str(lane_cfg.get("model", "gemma4:e4b")),
        airlock_locked=False,
        reason="Default $0 local-weights lane",
        estimated_saved_usd=0.015,
        classifier=str(advice.get("classifier") or "jev") if advice else "heuristic",
        confidence=float(advice.get("confidence", 1.0)) if advice else 1.0,
    )


def _resolve_provider_api_key(provider: str) -> Optional[str]:
    for env_name in PROVIDER_ENV_KEYS.get(provider, ()):
        val = os.environ.get(env_name)
        if val:
            return val
    return None


class OneDoorStats:
    def __init__(self, state_dir: Path) -> None:
        self._lock = threading.Lock()
        self._log_path = state_dir / "routing-receipts.jsonl"
        self.total_requests = 0
        self.local_requests = 0
        self.airlock_requests = 0
        self.cloud_burst_requests = 0
        self.airlock_blocked_fail_closed = 0
        self.estimated_saved_usd = 0.0

    def record(self, decision: RouteDecision, status_code: int) -> None:
        with self._lock:
            self.total_requests += 1
            if decision.lane == "airlock":
                self.airlock_requests += 1
                if status_code >= 500:
                    self.airlock_blocked_fail_closed += 1
            elif decision.lane == "local":
                self.local_requests += 1
            else:
                self.cloud_burst_requests += 1
            if status_code < 400:
                self.estimated_saved_usd = round(
                    self.estimated_saved_usd + decision.estimated_saved_usd, 4
                )
            entry = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "lane": decision.lane,
                "provider": decision.provider,
                "model": decision.model,
                "airlock_locked": decision.airlock_locked,
                "status_code": status_code,
                "estimated_saved_usd": decision.estimated_saved_usd if status_code < 400 else 0.0,
            }
            try:
                self._log_path.parent.mkdir(parents=True, exist_ok=True)
                with self._log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry) + "\n")
            except Exception:
                pass

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            local_total = self.local_requests + self.airlock_requests
            local_pct = round((local_total / self.total_requests) * 100.0, 1) if self.total_requests else 0.0
            return {
                "total_requests": self.total_requests,
                "local_requests": self.local_requests,
                "airlock_requests": self.airlock_requests,
                "cloud_burst_requests": self.cloud_burst_requests,
                "airlock_blocked_fail_closed": self.airlock_blocked_fail_closed,
                "local_share_pct": local_pct,
                "estimated_saved_usd": self.estimated_saved_usd,
            }


def _forward_chat_completion(
    decision: RouteDecision,
    payload: Dict[str, Any],
    timeout: float = 60.0,
    memory_bridge: Optional[ForeverBrainBridge] = None,
) -> Tuple[int, Dict[str, Any]]:
    url = decision.endpoint.rstrip("/") + "/chat/completions"
    out_payload = dict(payload)
    out_payload["model"] = decision.model

    recalled: List[Dict[str, Any]] = []
    if memory_bridge is not None:
        prompt_text = _extract_prompt_text(payload)
        # SECURITY INVARIANT: Cloud burst turns NEVER see airlock-namespace memories
        recalled = memory_bridge.recall(
            prompt_text,
            allow_airlock_namespace=(decision.lane != "cloud_burst"),
            limit=3,
        )
        if recalled and isinstance(out_payload.get("messages"), list):
            mem_block = "\n".join(f"- [{m['namespace']}] {m['content']}" for m in recalled)
            sys_msg = {
                "role": "system",
                "content": f"[Forever Brain Sovereign Context — recalled locally]\n{mem_block}",
            }
            out_payload["messages"] = [sys_msg] + list(out_payload["messages"])

    body = json.dumps(out_payload).encode("utf-8")

    req_headers = {
        "Content-Type": "application/json",
        "User-Agent": "NextArk-One-Door/0.1",
    }
    if decision.lane == "cloud_burst":
        key = _resolve_provider_api_key(decision.provider)
        if not key:
            return 401, {
                "error": {
                    "type": "cloud_key_missing",
                    "message": f"No API key set in environment for cloud burst provider '{decision.provider}'.",
                }
            }
        req_headers["Authorization"] = f"Bearer {key}"

    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            mem_receipt = None
            if memory_bridge is not None:
                user_txt = _extract_prompt_text(payload).strip()
                if user_txt:
                    ns = "airlock" if decision.airlock_locked else "default"
                    mem_receipt = memory_bridge.remember(
                        user_txt[:500],
                        namespace=ns,
                        lane=decision.lane,
                        source="one-door-proxy",
                    )
            data["nextark_one_door"] = {
                "lane": decision.lane,
                "provider": decision.provider,
                "airlock_locked": decision.airlock_locked,
                "reason": decision.reason,
                "forever_brain_recalled": len(recalled),
                "forever_brain_receipt": mem_receipt["id"] if mem_receipt else None,
            }
            return resp.status, data
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        return exc.code, {"error": {"type": "upstream_http_error", "message": err_body[:500]}}
    except Exception as exc:
        if decision.airlock_locked:
            return 503, {
                "error": {
                    "type": "airlock_fail_closed",
                    "message": f"Airlock local endpoint unavailable ({exc}). Fail-closed: refused cloud burst.",
                }
            }
        return 502, {
            "error": {
                "type": "upstream_unreachable",
                "message": f"Upstream '{decision.endpoint}' unreachable: {exc}",
            }
        }


def make_proxy_server(
    host: str = "127.0.0.1",
    port: int = 4040,
    config: Optional[Dict[str, Any]] = None,
    state_dir: Optional[Path] = None,
) -> ThreadingHTTPServer:
    resolved_dir = Path(state_dir) if state_dir is not None else DEFAULT_STATE_DIR
    active_config = config or load_approved_config(resolved_dir)
    if not active_config:
        raise RuntimeError(
            "No approved One-Door config found. Run `one-door assess`, `one-door propose`, and `one-door approve` first."
        )
    stats = OneDoorStats(resolved_dir)
    memory_bridge = (
        ForeverBrainBridge(resolved_dir)
        if active_config.get("forever_brain_enabled", True)
        else None
    )

    class OneDoorHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "service": "nextark-one-door",
                        "version": "0.1.0",
                        "hardware_tier": active_config.get("hardware_tier"),
                        "forever_brain_enabled": active_config.get("forever_brain_enabled", True),
                        "airlock_fail_closed": True,
                        "stats": stats.snapshot(),
                    },
                )
                return
            if self.path == "/stats":
                self._send_json(200, stats.snapshot())
                return
            if self.path == "/v1/models":
                self._send_json(
                    200,
                    {
                        "object": "list",
                        "data": [
                            {"id": "one-door/auto", "object": "model", "owned_by": "nextark"},
                            {"id": "one-door/local", "object": "model", "owned_by": "nextark"},
                            {"id": "one-door/airlock", "object": "model", "owned_by": "nextark"},
                            {"id": "one-door/cloud", "object": "model", "owned_by": "nextark"},
                        ],
                    },
                )
                return
            self._send_json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                self._send_json(400, {"error": "invalid_json"})
                return

            req_headers = {k: v for k, v in self.headers.items()}
            decision = decide_route(active_config, payload, req_headers)

            if self.path == "/v1/route-preview":
                self._send_json(200, {"ok": True, "decision": decision.to_dict()})
                return

            if self.path == "/v1/chat/completions":
                code, resp_obj = _forward_chat_completion(
                    decision, payload, memory_bridge=memory_bridge
                )
                stats.record(decision, code)
                self._send_json(code, resp_obj)
                return

            self._send_json(404, {"error": "not_found"})

    return ThreadingHTTPServer((host, port), OneDoorHandler)
