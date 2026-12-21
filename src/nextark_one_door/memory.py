"""Sovereign Forever Brain memory adapter for NextArk One-Door v0.1.

Provides a lightweight, local-only, source-attributed memory bridge that:
  1. Recalls matching memories from the local Forever Brain vault (never leaves disk
     on Airlock turns — Airlock queries stay strictly isolated).
  2. Stores signed turn receipts & distilled takeaways back into the local vault.
  3. Zero third-party dependencies (pure Python stdlib SQLite + SHA-256).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


class ForeverBrainBridge:
    """Local sovereign memory vault with strict Airlock namespace isolation."""

    def __init__(self, state_dir: Path) -> None:
        self.db_path = Path(state_dir) / "forever-brain-onedoor.sqlite3"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    lane TEXT NOT NULL,
                    content TEXT NOT NULL,
                    source TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memories_ns ON memories(namespace, created_at DESC)"
            )

    def remember(
        self,
        content: str,
        *,
        namespace: str = "default",
        lane: str = "local",
        source: str = "one-door",
    ) -> Dict[str, Any]:
        ts = datetime.now(timezone.utc).isoformat()
        digest = hashlib.sha256(f"{namespace}:{lane}:{content}:{ts}".encode("utf-8")).hexdigest()
        mem_id = "fbm_" + digest[:12]
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO memories (id, namespace, lane, content, source, sha256, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (mem_id, namespace, lane, content, source, digest, ts),
            )
        return {
            "id": mem_id,
            "namespace": namespace,
            "lane": lane,
            "sha256": digest,
            "created_at": ts,
        }

    def recall(
        self,
        query: str,
        *,
        allow_airlock_namespace: bool = False,
        limit: int = 3,
    ) -> List[Dict[str, Any]]:
        """Recall relevant local memories.

        SECURITY INVARIANT: Cloud burst turns MUST pass allow_airlock_namespace=False
        so private Airlock memories are NEVER injected into cloud prompts.
        """
        tokens = [t.lower() for t in query.split() if len(t) >= 3][:8]
        with self._connect() as conn:
            if allow_airlock_namespace:
                rows = conn.execute(
                    "SELECT id, namespace, lane, content, source, created_at FROM memories ORDER BY created_at DESC LIMIT 100"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, namespace, lane, content, source, created_at FROM memories WHERE namespace != 'airlock' ORDER BY created_at DESC LIMIT 100"
                ).fetchall()

        scored: List[tuple[int, Dict[str, Any]]] = []
        for r in rows:
            txt = r["content"].lower()
            score = sum(1 for tok in tokens if tok in txt) if tokens else 1
            if score > 0:
                scored.append((score, dict(r)))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _, item in scored[:limit]]

    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM memories").fetchone()
            return int(row["c"]) if row else 0
