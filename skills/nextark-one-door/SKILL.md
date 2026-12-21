---
name: nextark-one-door
description: Run NextArk's hardware-aware Assess -> Propose -> Approve workflow to configure a local-first ($0 weights) + optional cloud burst hybrid AI front door backed by Forever Brain memory.
---

# NextArk One-Door Skill

Use this skill whenever a user wants to connect their local hardware (Apple Silicon, Linux/NVIDIA) and their trusted cloud ecosystems (Google, Apple, OpenAI, DeepSeek, etc.) through **one simple front door** backed by **Forever Brain**.

## Mandatory 3-Step Protocol (Never Skip Approval)

1. **Assess (Read-Only):** Call `one_door_assess` (or run `one-door assess`). Inspect the user's real hardware tier, running local runtimes (Ollama, MLX, LM Studio), Forever Brain presence, and configured cloud providers. Never read or print API keys.
2. **Propose:** Call `one_door_propose` (or run `one-door propose`). Present the 3-lane plan clearly in plain English:
   - **Airlock Lane (Private / Sanctuary):** Hard-locked local-only, fail-closed (never bursts to cloud).
   - **Default Local Lane ($0):** Handles 80–90% of daily turns on local weights.
   - **Cloud Burst Lane (Optional):** Escalates heavy tasks to the user's trusted cloud provider.
3. **Approve:** Wait for explicit human approval before calling `one_door_approve` (or `one-door approve --by <name>`). Return the signed `receipt_id` and `config_sha256`.

## Verify Routing

Use `one_door_route_preview` to prove that private/Airlock prompts stay hard-locked local even if cloud burst is requested.
