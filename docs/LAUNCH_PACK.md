# NextArk One-Door — Tomorrow's Launch Pack (Dec 21, 2026)

## 1. 3-Command Live Demo Runbook (For Screen Recording on M6/M5)

Run these 3 commands while recording a 30-second terminal/screen capture so viewers see 100% real software:

```bash
cd /Users/m6/NextArk/Antigravity/projects/nextark-one-door

# Step 1: Read-only hardware scan (zero files touched, zero secrets read)
PYTHONPATH=src python3 -m nextark_one_door.cli assess

# Step 2: Hardware-aware 3-lane proposal ($0 local + Airlock + optional cloud burst)
PYTHONPATH=src python3 -m nextark_one_door.cli propose

# Step 3: Explicit human approval + Airlock fail-closed proof
PYTHONPATH=src python3 -m nextark_one_door.cli approve --by jay
PYTHONPATH=src python3 -m nextark_one_door.cli route-preview "Review my tax return privately" --model one-door/cloud
```

*(Watch that last command return `"lane": "airlock", "airlock_locked": true` even though `--model one-door/cloud` was requested!)*

---

## 2. YouTube Title & Description (16:9 Master + 9:16 Short)

**Title:** `I Built One Front Door for Apple Silicon + Local AI + Cloud Agents (NextArk One-Door)`

**Description:**
```text
I've loved Apple and Google since I was a kid — the tech is incredible, but trying to use your own Mac alongside the AI tools you trust turns into a spiderweb of 10 different front doors, split memory, and monthly cloud bills for stuff your own hardware runs free.

So we built NextArk One-Door: an open-source, hardware-aware front door (MCP + CLI + local OpenAI-compatible proxy) powered by Forever Brain.

How it works (Assess -> Propose -> Approve):
1. Assess (Read-Only): Scans your real hardware (RAM, Apple Silicon/GPU, local runtimes) without touching a file or reading a key.
2. Propose: Maps a 3-lane plan tailored to your box — ~80% daily work on $0 local weights, private data hard-locked offline in a fail-closed Airlock, and optional cloud burst only when you opt in.
3. Approve: Writes a SHA-256 signed local config and unifies every lane under Forever Brain sovereign memory.

Read the One-Door Pathway paper & explore the lab:
https://nextarkdao.com

Forever Brain MCP (PyPI):
uvx forever-brain-mcp==0.1.1
https://github.com/NextArkDAO/forever-brain-mcp
```

---

## 3. X Post (`@NextArkDAO`)

```text
I've been a fan of Apple and Google since I was a kid.

The tech is wild — but trying to use your own Mac with all the AI tools you trust turns into a spiderweb of 10 different front doors, split memory, and cloud bills for work your own hardware runs for $0.

So we built NextArk One-Door (open source, MCP + local proxy, powered by Forever Brain):

1. Assess — scans your real hardware (read-only, zero keys touched)
2. Propose — 3 lanes: ~80% $0 local, fail-closed private Airlock, optional cloud burst
3. Approve — signs a local SHA-256 receipt and unifies memory in Forever Brain

One door for the hardware you own and the ecosystems you trust.

https://nextarkdao.com
```

---

## 4. LinkedIn Post (`linkedin.com/in/nextarkdao`)

```text
I've followed Apple and Google since I was a kid, and I genuinely enjoy building inside both ecosystems.

The friction today isn't model quality — it's that everyday builders have to fight a spiderweb of ten different front doors just to connect their own local Apple Silicon hardware with the cloud agents they already trust.

So we built NextArk One-Door: an open-source MCP server + local-first router backed by Forever Brain.

It runs a simple 3-step loop inside any agent you already use:
• Assess (read-only): Detects your real RAM, chip, local runtimes, and Forever Brain — zero secrets read.
• Propose: Recommends a 3-lane split — ~80% of daily turns on $0 local weights, private context hard-locked offline in a fail-closed Airlock, and optional cloud burst only for heavy reasoning.
• Approve: Writes a SHA-256 signed local config and shares one sovereign memory layer across every model.

No cloud bashing, no vendor lock-in — just one clean door so builders can actually enjoy their own hardware again.

Explore the lab: https://nextarkdao.com
```

---

## 5. Staged Media Files Ready to Upload
- **16:9 YouTube Master:** `/Users/m6/NextArk/Antigravity/projects/nextark-one-door/media/nextark-one-door-launch-16x9-youtube.mp4`
- **9:16 Shorts / Reels / X Cut:** `/Users/m6/NextArk/Antigravity/projects/nextark-one-door/media/nextark-one-door-launch-9x16-shorts.mp4`
