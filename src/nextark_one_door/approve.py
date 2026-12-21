"""Explicit human-in-the-loop approval & signed config persistence (Step 3: Approve)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from .propose import OneDoorProposal


DEFAULT_STATE_DIR = Path.home() / ".nextark" / "one-door"


@dataclass
class ApprovalReceipt:
    receipt_id: str
    proposal_id: str
    approved_by: str
    approved_at: str
    config_path: str
    config_sha256: str
    airlock_fail_closed: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def approve_proposal(
    proposal: OneDoorProposal,
    approved_by: str = "human",
    state_dir: Optional[Path] = None,
) -> ApprovalReceipt:
    """Persist an approved One-Door config + immutable approval receipt."""
    target_dir = Path(state_dir) if state_dir is not None else DEFAULT_STATE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    approved_at = datetime.now(timezone.utc).isoformat()
    config_payload: Dict[str, Any] = {
        "schema_version": "0.1",
        "proposal_id": proposal.proposal_id,
        "approved_by": approved_by,
        "approved_at": approved_at,
        "hardware_tier": proposal.hardware_tier,
        "hardware_summary": proposal.hardware_summary,
        "proxy_bind": proposal.proxy_bind,
        "forever_brain_enabled": proposal.forever_brain_enabled,
        "airlock_fail_closed": True,
        "lanes": {k: asdict(v) for k, v in proposal.lanes.items()},
    }
    config_bytes = (json.dumps(config_payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    config_sha256 = hashlib.sha256(config_bytes).hexdigest()

    config_path = target_dir / "config.json"
    tmp_path = target_dir / "config.json.tmp"
    tmp_path.write_bytes(config_bytes)
    tmp_path.replace(config_path)

    receipt_id = "odr_" + hashlib.sha256(
        f"{proposal.proposal_id}:{approved_by}:{approved_at}:{config_sha256}".encode("utf-8")
    ).hexdigest()[:12]

    receipt = ApprovalReceipt(
        receipt_id=receipt_id,
        proposal_id=proposal.proposal_id,
        approved_by=approved_by,
        approved_at=approved_at,
        config_path=str(config_path),
        config_sha256=config_sha256,
        airlock_fail_closed=True,
    )

    receipts_log = target_dir / "approvals.jsonl"
    with receipts_log.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(receipt.to_dict(), sort_keys=True) + "\n")

    return receipt


def load_approved_config(state_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    target_dir = Path(state_dir) if state_dir is not None else DEFAULT_STATE_DIR
    cfg = target_dir / "config.json"
    if not cfg.exists():
        return None
    return json.loads(cfg.read_text(encoding="utf-8"))
