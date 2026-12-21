"""Stdlib-only stdio MCP server for NextArk One-Door v0.1.

Exposes 5 tools to any MCP-compatible AI agent (Antigravity, Hermes, Cursor, Claude Code):
  - one_door_assess         (read-only hardware & ecosystem scan)
  - one_door_propose        (generate 3-lane hybrid proposal + savings estimate)
  - one_door_approve        (explicit human-approved config + SHA-256 receipt write)
  - one_door_route_preview  (dry-run 3-lane routing decision with Airlock check)
  - one_door_status         (read current approved config & routing receipt totals)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__
from .approve import DEFAULT_STATE_DIR, approve_proposal, load_approved_config
from .assess import run_assessment
from .propose import build_proposal
from .router import decide_route

TOOLS: List[Dict[str, Any]] = [
    {
        "name": "one_door_assess",
        "description": "Read-only scan of local hardware (CPU/RAM/Apple Silicon/GPU/disk), local runtimes (Ollama/MLX/LM Studio), Forever Brain presence, and configured cloud ecosystems (boolean only, never reads secrets).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "probe_network": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "one_door_propose",
        "description": "Generate a hardware-aware 3-lane One-Door proposal (Airlock Local-Only, Default $0 Local, Optional Cloud Burst) with Forever Brain memory and estimated monthly savings. Does not write any files.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "baseline_monthly_cloud_spend_usd": {"type": "number", "default": 120.0},
                "proxy_port": {"type": "integer", "default": 4040},
                "probe_network": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "one_door_approve",
        "description": "Apply and sign an approved One-Door proposal after explicit human approval, writing ~/.nextark/one-door/config.json and an immutable SHA-256 approval receipt.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "approved_by": {"type": "string", "default": "human"},
                "baseline_monthly_cloud_spend_usd": {"type": "number", "default": 120.0},
                "proxy_port": {"type": "integer", "default": 4040},
                "probe_network": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "one_door_route_preview",
        "description": "Dry-run the 3-lane hybrid router on a sample prompt/model alias to verify whether it stays local ($0), locks to fail-closed Airlock, or bursts to cloud.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "model": {"type": "string", "default": "one-door/auto"},
                "airlock": {"type": "boolean", "default": False},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "one_door_status",
        "description": "Return current approved One-Door configuration and local routing receipt summary.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def handle_tool_call(
    name: str,
    arguments: Dict[str, Any],
    state_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    target_dir = Path(state_dir) if state_dir is not None else DEFAULT_STATE_DIR

    if name == "one_door_assess":
        report = run_assessment(probe_network=bool(arguments.get("probe_network", True)))
        return report.to_dict()

    if name == "one_door_propose":
        report = run_assessment(probe_network=bool(arguments.get("probe_network", True)))
        proposal = build_proposal(
            report,
            baseline_monthly_cloud_spend_usd=float(arguments.get("baseline_monthly_cloud_spend_usd", 120.0)),
            proxy_port=int(arguments.get("proxy_port", 4040)),
        )
        return proposal.to_dict()

    if name == "one_door_approve":
        report = run_assessment(probe_network=bool(arguments.get("probe_network", True)))
        proposal = build_proposal(
            report,
            baseline_monthly_cloud_spend_usd=float(arguments.get("baseline_monthly_cloud_spend_usd", 120.0)),
            proxy_port=int(arguments.get("proxy_port", 4040)),
        )
        receipt = approve_proposal(
            proposal,
            approved_by=str(arguments.get("approved_by") or "human"),
            state_dir=target_dir,
        )
        return {"proposal": proposal.to_dict(), "receipt": receipt.to_dict()}

    if name == "one_door_route_preview":
        cfg = load_approved_config(target_dir)
        if not cfg:
            report = run_assessment(probe_network=False)
            proposal = build_proposal(report)
            cfg = {"lanes": {k: v.__dict__ for k, v in proposal.lanes.items()}}
        headers = {"X-NextArk-Airlock": "1"} if arguments.get("airlock") else {}
        decision = decide_route(
            cfg,
            {
                "model": arguments.get("model", "one-door/auto"),
                "messages": [{"role": "user", "content": str(arguments.get("prompt", ""))}],
            },
            headers=headers,
        )
        return decision.to_dict()

    if name == "one_door_status":
        cfg = load_approved_config(target_dir)
        return {
            "approved": cfg is not None,
            "state_dir": str(target_dir),
            "config": cfg,
        }

    raise ValueError(f"Unknown tool: {name}")


def handle_jsonrpc_message(
    msg: Dict[str, Any],
    state_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    method = msg.get("method")
    req_id = msg.get("id")

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "nextark-one-door", "version": __version__},
            },
        }

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        params = msg.get("params") or {}
        tool_name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        try:
            data = handle_tool_call(tool_name, args, state_dir=state_dir)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(data, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        resp = handle_jsonrpc_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
