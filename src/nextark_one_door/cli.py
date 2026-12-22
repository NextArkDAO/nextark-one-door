"""CLI entrypoint for NextArk One-Door v0.1 (`one-door`)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import List, Optional

from . import __version__
from .approve import DEFAULT_STATE_DIR, approve_proposal, load_approved_config
from .assess import run_assessment
from .mcp_server import main as mcp_main
from .propose import build_proposal
from .router import decide_route, make_proxy_server


def _print_json(obj: object) -> None:
    print(json.dumps(obj, indent=2))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="one-door",
        description="NextArk One-Door — Hardware-aware hybrid AI front door (Assess -> Propose -> Approve).",
    )
    parser.add_argument("--version", action="version", version=f"nextark-one-door {__version__}")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)

    sub = parser.add_subparsers(dest="cmd", required=True)

    p_assess = sub.add_parser("assess", help="Read-only scan of hardware, local runtimes, Forever Brain & cloud keys.")
    p_assess.add_argument("--no-network", action="store_true", help="Skip localhost HTTP runtime probes.")

    p_propose = sub.add_parser("propose", help="Generate a 3-lane hybrid proposal without writing files.")
    p_propose.add_argument("--spend", type=float, default=120.0, help="Baseline monthly cloud spend (USD).")
    p_propose.add_argument("--port", type=int, default=4040, help="Local One-Door proxy port.")
    p_propose.add_argument("--no-network", action="store_true")

    p_approve = sub.add_parser("approve", help="Approve and persist the proposed One-Door config + SHA-256 receipt.")
    p_approve.add_argument("--by", default="human", help="Approver label (e.g. jay).")
    p_approve.add_argument("--spend", type=float, default=120.0)
    p_approve.add_argument("--port", type=int, default=4040)
    p_approve.add_argument("--no-network", action="store_true")

    p_serve = sub.add_parser("serve", help="Start the local OpenAI-compatible One-Door proxy server.")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=4040)

    p_preview = sub.add_parser("route-preview", help="Dry-run routing decision for a sample prompt.")
    p_preview.add_argument("prompt", help="Sample prompt text.")
    p_preview.add_argument("--model", default="one-door/auto")
    p_preview.add_argument("--airlock", action="store_true")

    sub.add_parser("status", help="Show current approved One-Door config.")
    sub.add_parser("mcp", help="Run the stdio MCP server (`one-door-mcp`).")

    p_init = sub.add_parser("init", help="Generate drop-in One-Door + Forever Brain config for Antigravity or Hermes.")
    p_init.add_argument("--harness", required=True, choices=("antigravity", "hermes"), help="Target agent harness.")
    p_init.add_argument("--port", type=int, default=4040, help="Local One-Door proxy port.")
    p_init.add_argument("--embedding-url", default="http://127.0.0.1:11434/v1/embeddings", help="Loopback local embedding URL (e.g. EmbeddingGemma 2 / Ollama).")

    args = parser.parse_args(argv)

    if args.cmd == "assess":
        _print_json(run_assessment(probe_network=not args.no_network).to_dict())
        return 0

    if args.cmd == "propose":
        report = run_assessment(probe_network=not args.no_network)
        proposal = build_proposal(report, baseline_monthly_cloud_spend_usd=args.spend, proxy_port=args.port)
        _print_json(proposal.to_dict())
        return 0

    if args.cmd == "approve":
        report = run_assessment(probe_network=not args.no_network)
        proposal = build_proposal(report, baseline_monthly_cloud_spend_usd=args.spend, proxy_port=args.port)
        receipt = approve_proposal(proposal, approved_by=args.by, state_dir=args.state_dir)
        _print_json({"proposal": proposal.to_dict(), "receipt": receipt.to_dict()})
        return 0

    if args.cmd == "status":
        cfg = load_approved_config(args.state_dir)
        _print_json({"approved": cfg is not None, "state_dir": str(args.state_dir), "config": cfg})
        return 0

    if args.cmd == "route-preview":
        cfg = load_approved_config(args.state_dir)
        if not cfg:
            report = run_assessment(probe_network=False)
            proposal = build_proposal(report)
            cfg = {"lanes": {k: v.__dict__ for k, v in proposal.lanes.items()}}
        headers = {"X-NextArk-Airlock": "1"} if args.airlock else {}
        decision = decide_route(
            cfg,
            {"model": args.model, "messages": [{"role": "user", "content": args.prompt}]},
            headers=headers,
        )
        _print_json(decision.to_dict())
        return 0

    if args.cmd == "serve":
        srv = make_proxy_server(host=args.host, port=args.port, state_dir=args.state_dir)
        print(f"[nextark-one-door] Listening on http://{args.host}:{args.port}/v1", flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return 0

    if args.cmd == "mcp":
        mcp_main()
        return 0

    if args.cmd == "init":
        proxy_url = f"http://127.0.0.1:{args.port}/v1"
        if args.harness == "antigravity":
            snippet = {
                "harness": "antigravity",
                "one_door_proxy_url": proxy_url,
                "mcpServers": {
                    "nextark-one-door": {
                        "command": "one-door-mcp",
                        "args": [],
                        "env": {
                            "NEXTARK_EMBEDDING_URL": args.embedding_url,
                        },
                    },
                    "forever-brain": {
                        "command": "uvx",
                        "args": ["forever-brain-mcp==0.1.1"],
                    },
                },
                "notes": "Links NextArk One-Door (3-lane local/Airlock/cloud router) + Forever Brain sovereign memory inside Antigravity.",
            }
        else:
            snippet = {
                "harness": "hermes",
                "one_door_proxy_url": proxy_url,
                "config_yaml_snippet": {
                    "model": {
                        "provider": "custom",
                        "base_url": proxy_url,
                        "default": "one-door/auto",
                    },
                    "mcp_servers": {
                        "nextark-one-door": {
                            "command": "one-door-mcp",
                            "args": [],
                            "env": {
                                "NEXTARK_EMBEDDING_URL": args.embedding_url,
                            },
                        },
                        "forever-brain": {
                            "command": "uvx",
                            "args": ["forever-brain-mcp==0.1.1"],
                        },
                    },
                },
                "notes": "Links NextArk One-Door + Forever Brain sovereign memory inside Hermes Agent (Desktop & iOS).",
            }
        _print_json(snippet)
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
