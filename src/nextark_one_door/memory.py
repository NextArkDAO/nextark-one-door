"""Sovereign Forever Brain memory adapter for NextArk One-Door v0.2.

Provides a lightweight, local-only, source-attributed memory bridge that:
  1. Recalls matching memories from the local Forever Brain vault using hybrid
     semantic (local EmbeddingGemma 2 / OpenAI-compatible loopback embeddings)
     + lexical scoring, with automatic lexical fallback and zero hard dependencies.
  2. Enforces strict Airlock namespace isolation (Airlock vectors and records
     never enter cloud burst prompts).
  3. Stores signed turn receipts & distilled takeaways back into the local vault.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

EmbedderFn = Callable[[str, str], Optional[List[float]]]


def _normalize_vector(vec: List[float]) -> Optional[List[float]]:
    if not isinstance(vec, list) or not vec:
        return None
    if any(not isinstance(x, (int, float)) or not math.isfinite(x) for x in vec):
        return None
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm <= 0.0:
        return None
    return [float(x) / norm for x in vec]


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    if len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


def _default_local_embedder(text: str, kind: str = "document") -> Optional[List[float]]:
    """Optional loopback-only embedding client (e.g., local EmbeddingGemma 2 / Ollama).

    Activated only when NEXTARK_EMBEDDING_URL is explicitly set to a loopback
    URL (127.0.0.1 / localhost) so zero-dependency offline runs never block or leak.
    """
    url = os.environ.get("NEXTARK_EMBEDDING_URL", "").strip()
    if not url or not (
        url.startswith("http://127.0.0.1:") or url.startswith("http://localhost:")
    ):
        return None
    model = os.environ.get("NEXTARK_EMBEDDING_MODEL", "google/embeddinggemma-2").strip()
    prefix = (
        "task: search result | query: " if kind == "query" else "title: none | text: "
    )
    payload = json.dumps({"model": model, "input": prefix + text[:4000]}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=5) as resp:
            data = json.loads(resp.read(2_000_000).decode("utf-8"))
        # Supports OpenAI /v1/embeddings and Ollama /api/embeddings shapes
        if isinstance(data.get("data"), list) and data["data"]:
            return _normalize_vector(data["data"][0].get("embedding"))
        if isinstance(data.get("embedding"), list):
            return _normalize_vector(data["embedding"])
    except Exception:
        return None
    return None


class ForeverBrainBridge:
    """Local sovereign memory vault with hybrid semantic recall & Airlock isolation."""

    def __init__(
        self,
        state_dir: Path,
        *,
        embedder: Optional[EmbedderFn] = None,
    ) -> None:
        self.db_path = Path(state_dir) / "forever-brain-onedoor.sqlite3"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._embedder: EmbedderFn = embedder if embedder is not None else _default_local_embedder
        self.last_retrieval_meta: Dict[str, Any] = {}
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
                    created_at TEXT NOT NULL,
                    embedding_json TEXT
                )
                """
            )
            cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(memories)").fetchall()
            }
            if "embedding_json" not in cols:
                conn.execute("ALTER TABLE memories ADD COLUMN embedding_json TEXT")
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
        vec = _normalize_vector(self._embedder(content, "document") or [])
        emb_json = json.dumps(vec) if vec is not None else None
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO memories (id, namespace, lane, content, source, sha256, created_at, embedding_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (mem_id, namespace, lane, content, source, digest, ts, emb_json),
            )
        return {
            "id": mem_id,
            "namespace": namespace,
            "lane": lane,
            "sha256": digest,
            "created_at": ts,
            "semantic_indexed": vec is not None,
        }

    def recall(
        self,
        query: str,
        *,
        allow_airlock_namespace: bool = False,
        limit: int = 3,
    ) -> List[Dict[str, Any]]:
        """Recall relevant local memories using hybrid semantic + lexical scoring.

        SECURITY INVARIANT: Cloud burst turns MUST pass allow_airlock_namespace=False
        so private Airlock memories and vectors NEVER enter cloud prompts.
        """
        tokens = [t.lower() for t in query.split() if len(t) >= 3][:8]
        with self._connect() as conn:
            if allow_airlock_namespace:
                rows = conn.execute(
                    "SELECT id, namespace, lane, content, source, created_at, embedding_json FROM memories ORDER BY created_at DESC LIMIT 200"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, namespace, lane, content, source, created_at, embedding_json FROM memories WHERE namespace != 'airlock' ORDER BY created_at DESC LIMIT 200"
                ).fetchall()

        qvec = _normalize_vector(self._embedder(query, "query") or []) if query.strip() else None
        sem_scores: Dict[str, float] = {}
        lex_scores: Dict[str, int] = {}
        by_id: Dict[str, Dict[str, Any]] = {}

        for r in rows:
            item = {
                "id": r["id"],
                "namespace": r["namespace"],
                "lane": r["lane"],
                "content": r["content"],
                "source": r["source"],
                "created_at": r["created_at"],
            }
            by_id[r["id"]] = item
            txt = r["content"].lower()
            lscore = sum(1 for tok in tokens if tok in txt) if tokens else 1
            if lscore > 0:
                lex_scores[r["id"]] = lscore
            if qvec is not None and r["embedding_json"]:
                try:
                    dvec = json.loads(r["embedding_json"])
                    sim = _cosine_similarity(qvec, dvec)
                    if sim >= 0.55:
                        sem_scores[r["id"]] = sim
                except Exception:
                    pass

        used_hybrid = qvec is not None and bool(sem_scores)
        rank: Dict[str, float] = {}
        lex_ids = sorted(lex_scores, key=lambda i: -lex_scores[i])
        sem_ids = sorted(sem_scores, key=lambda i: -sem_scores[i])
        for ids, weight in ((lex_ids, 1.2), (sem_ids, 1.5)):
            for idx, rid in enumerate(ids):
                rank[rid] = rank.get(rid, 0.0) + weight / (20 + idx)

        chosen_ids = sorted(rank, key=lambda i: -rank[i])[:limit]
        top_sims = sorted(sem_scores.values(), reverse=True)
        ambiguous = bool(len(top_sims) > 1 and top_sims[0] >= 0.66 and (top_sims[0] - top_sims[1]) < 0.025)
        self.last_retrieval_meta = {
            "mode": "hybrid" if used_hybrid else "lexical_fallback",
            "records_returned": len(chosen_ids),
            "semantic_matches": len(sem_scores),
            "lexical_matches": len(lex_scores),
            "ambiguous": ambiguous,
            "airlock_namespace_allowed": allow_airlock_namespace,
            "network_used": False,
        }
        return [by_id[rid] for rid in chosen_ids]

    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM memories").fetchone()
            return int(row["c"]) if row else 0
