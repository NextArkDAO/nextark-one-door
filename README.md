# NextArk One-Door (`v0.1.0`)

**One front door for the hardware you own and the ecosystems you trust.**

NextArk One-Door is a stdlib-only, hardware-aware hybrid AI router + MCP server that follows a strict **Assess → Propose → Approve** loop:

1. **Assess (Read-Only):** Inspects your machine (Apple Silicon unified RAM / GPU / CPU / disk), running local runtimes (`Ollama`, `MLX`, `LM Studio`), **Forever Brain** presence, and configured cloud ecosystems (boolean only — never prints keys).
2. **Propose:** Generates a plain-English 3-lane plan tailored to your exact hardware tier:
   - **Airlock Lane:** Hard-locked local-only, **fail-closed** (never leaks private/family context to cloud, even if local is offline).
   - **Default Local Lane (`$0`):** Runs 80–90% of daily turns on local weights.
   - **Cloud Burst Lane:** Optional frontier burst for heavy reasoning/coding.
3. **Approve:** Writes `~/.nextark/one-door/config.json` + an immutable SHA-256 approval receipt only after you explicitly approve.

## Quickstart

```bash
PYTHONPATH=src python3 -m nextark_one_door.cli assess
PYTHONPATH=src python3 -m nextark_one_door.cli propose
PYTHONPATH=src python3 -m nextark_one_door.cli approve --by jay
PYTHONPATH=src python3 -m nextark_one_door.cli serve
```

## MCP Server (Any Agent)

```bash
PYTHONPATH=src python3 -m nextark_one_door.mcp_server
```

Exposes 5 tools: `one_door_assess`, `one_door_propose`, `one_door_approve`, `one_door_route_preview`, `one_door_status`.
