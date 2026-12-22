"""Unit & integration tests for NextArk One-Door v0.1."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from nextark_one_door.approve import approve_proposal, load_approved_config
from nextark_one_door.assess import (
    AssessmentReport,
    HardwareProfile,
    LocalRuntimeStatus,
    classify_hardware_tier,
    run_assessment,
)
from nextark_one_door.mcp_server import handle_jsonrpc_message
from nextark_one_door.memory import ForeverBrainBridge
from nextark_one_door.propose import build_proposal
from nextark_one_door.router import decide_route, make_proxy_server


def _fake_report(ram_gb: float = 36.0, local_endpoint: str = "http://127.0.0.1:11434/v1") -> AssessmentReport:
    return AssessmentReport(
        schema_version="0.1",
        assessed_at="2026-12-20T20:00:00Z",
        hostname="test-mac",
        hardware=HardwareProfile(
            os_name="Darwin",
            os_version="25.0",
            arch="arm64",
            chip_name="Apple M5 Pro",
            is_apple_silicon=True,
            cpu_cores=14,
            ram_gb=ram_gb,
            disk_free_gb=420.0,
            gpu_summary=f"Apple Silicon Unified Memory ({ram_gb:.0f} GB)",
            tier=classify_hardware_tier(ram_gb),
        ),
        local_runtimes=[
            LocalRuntimeStatus(
                name="mlx",
                installed=True,
                running=True,
                endpoint=local_endpoint,
                models=["glimmer_1_5"],
            )
        ],
        forever_brain_detected=True,
        forever_brain_paths=["~/.forever-brain"],
        cloud_ecosystems_configured={"google_gemini": True, "openai": False, "anthropic": False, "deepseek": False, "openrouter": False},
    )


class OneDoorTests(unittest.TestCase):
    def test_hardware_tier_classification(self) -> None:
        self.assertEqual(classify_hardware_tier(8.0), "light")
        self.assertEqual(classify_hardware_tier(16.0), "mid")
        self.assertEqual(classify_hardware_tier(36.0), "pro")
        self.assertEqual(classify_hardware_tier(64.0), "studio")

    def test_assess_is_read_only_and_returns_valid_profile(self) -> None:
        rep = run_assessment(probe_network=False)
        d = rep.to_dict()
        self.assertEqual(d["schema_version"], "0.1")
        self.assertGreater(d["hardware"]["cpu_cores"], 0)
        self.assertIn(d["hardware"]["tier"], ("light", "mid", "pro", "studio"))
        # Cloud ecosystems must only contain booleans (never key strings)
        for v in d["cloud_ecosystems_configured"].values():
            self.assertIsInstance(v, bool)

    def test_propose_and_approve_write_signed_receipt(self) -> None:
        rep = _fake_report(ram_gb=36.0)
        prop = build_proposal(rep, baseline_monthly_cloud_spend_usd=100.0)
        self.assertTrue(prop.proposal_id.startswith("odp_"))
        self.assertEqual(prop.hardware_tier, "pro")
        self.assertEqual(prop.estimated_local_share_pct, 88)
        self.assertEqual(prop.estimated_monthly_savings_usd, 88.0)
        self.assertFalse(prop.lanes["airlock"].allow_cloud_burst)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            receipt = approve_proposal(prop, approved_by="jay", state_dir=td)
            self.assertTrue(receipt.receipt_id.startswith("odr_"))
            self.assertTrue(receipt.airlock_fail_closed)
            cfg = load_approved_config(td)
            self.assertIsNotNone(cfg)
            self.assertEqual(cfg["proposal_id"], prop.proposal_id)
            self.assertEqual(cfg["approved_by"], "jay")
            self.assertTrue((td / "approvals.jsonl").exists())

    def test_airlock_overrides_cloud_burst_request(self) -> None:
        prop = build_proposal(_fake_report(ram_gb=36.0))
        cfg = {"lanes": {k: v.__dict__ for k, v in prop.lanes.items()}}

        # Even if caller explicitly asks for cloud burst, a private keyword MUST lock to airlock
        d1 = decide_route(
            cfg,
            {"model": "one-door/cloud", "messages": [{"role": "user", "content": "Review my tax return privately"}]},
        )
        self.assertEqual(d1.lane, "airlock")
        self.assertTrue(d1.airlock_locked)

        # Explicit Airlock header also overrides cloud burst
        d2 = decide_route(
            cfg,
            {"model": "one-door/cloud", "messages": [{"role": "user", "content": "Hello"}]},
            headers={"X-NextArk-Airlock": "1"},
        )
        self.assertEqual(d2.lane, "airlock")
        self.assertTrue(d2.airlock_locked)

        # Normal prompt defaults to $0 local lane
        d3 = decide_route(
            cfg,
            {"model": "one-door/auto", "messages": [{"role": "user", "content": "Summarize my notes"}]},
        )
        self.assertEqual(d3.lane, "local")
        self.assertFalse(d3.airlock_locked)

        # Non-sensitive explicit cloud burst routes to cloud_burst
        d4 = decide_route(
            cfg,
            {"model": "one-door/cloud", "messages": [{"role": "user", "content": "Refactor this module"}]},
        )
        self.assertEqual(d4.lane, "cloud_burst")
        self.assertFalse(d4.airlock_locked)

    def test_live_http_proxy_local_and_airlock_fail_closed(self) -> None:
        # Spin up a tiny mock local OpenAI server
        class MockLocal(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                out = json.dumps({
                    "id": "chatcmpl-local-1",
                    "model": body.get("model"),
                    "choices": [{"message": {"role": "assistant", "content": "Local $0 reply!"}}],
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        mock_srv = ThreadingHTTPServer(("127.0.0.1", 0), MockLocal)
        mock_port = mock_srv.server_address[1]
        threading.Thread(target=mock_srv.serve_forever, daemon=True).start()

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with tempfile.TemporaryDirectory() as tmp:
                td = Path(tmp)
                prop = build_proposal(_fake_report(ram_gb=36.0, local_endpoint=f"http://127.0.0.1:{mock_port}/v1"))
                approve_proposal(prop, approved_by="jay", state_dir=td)
                proxy = make_proxy_server(host="127.0.0.1", port=0, state_dir=td)
                proxy_port = proxy.server_address[1]
                threading.Thread(target=proxy.serve_forever, daemon=True).start()
                try:
                    # 1. Local $0 request succeeds
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{proxy_port}/v1/chat/completions",
                        data=json.dumps({"model": "one-door/auto", "messages": [{"role": "user", "content": "Hi"}]}).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with opener.open(req, timeout=5) as resp:
                        data = json.loads(resp.read().decode())
                        self.assertEqual(resp.status, 200)
                        self.assertEqual(data["nextark_one_door"]["lane"], "local")
                        self.assertEqual(data["choices"][0]["message"]["content"], "Local $0 reply!")

                    # 2. Shut down & close local mock socket and verify Airlock fails CLOSED (HTTP 503, never bursts)
                    mock_srv.shutdown()
                    mock_srv.server_close()
                    req2 = urllib.request.Request(
                        f"http://127.0.0.1:{proxy_port}/v1/chat/completions",
                        data=json.dumps({"model": "one-door/cloud", "messages": [{"role": "user", "content": "Open sanctuary vault"}]}).encode(),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        opener.open(req2, timeout=5)
                    self.assertEqual(ctx.exception.code, 503)
                    err_json = json.loads(ctx.exception.read().decode())
                    self.assertEqual(err_json["error"]["type"], "airlock_fail_closed")

                    # 3. Verify /stats recorded both turns and savings
                    with opener.open(f"http://127.0.0.1:{proxy_port}/stats", timeout=5) as sresp:
                        st = json.loads(sresp.read().decode())
                        self.assertEqual(st["total_requests"], 2)
                        self.assertEqual(st["local_requests"], 1)
                        self.assertEqual(st["airlock_blocked_fail_closed"], 1)
                        self.assertGreater(st["estimated_saved_usd"], 0.0)
                finally:
                    proxy.shutdown()
                    proxy.server_close()
        finally:
            mock_srv.server_close()

    def test_mcp_jsonrpc_full_assess_propose_approve_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            init = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, state_dir=td)
            self.assertEqual(init["result"]["serverInfo"]["name"], "nextark-one-door")

            lst = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, state_dir=td)
            names = {t["name"] for t in lst["result"]["tools"]}
            self.assertEqual(
                names,
                {"one_door_assess", "one_door_propose", "one_door_approve", "one_door_route_preview", "one_door_status"},
            )

            a = handle_jsonrpc_message(
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "one_door_assess", "arguments": {"probe_network": False}}},
                state_dir=td,
            )
            self.assertFalse(a["result"]["isError"])

            p = handle_jsonrpc_message(
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "one_door_propose", "arguments": {"probe_network": False}}},
                state_dir=td,
            )
            self.assertFalse(p["result"]["isError"])

            ap = handle_jsonrpc_message(
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "one_door_approve", "arguments": {"approved_by": "jay", "probe_network": False}}},
                state_dir=td,
            )
            self.assertFalse(ap["result"]["isError"])
            ap_data = json.loads(ap["result"]["content"][0]["text"])
            self.assertTrue(ap_data["receipt"]["receipt_id"].startswith("odr_"))

            rp = handle_jsonrpc_message(
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "one_door_route_preview", "arguments": {"prompt": "check private vault", "model": "one-door/cloud"}}},
                state_dir=td,
            )
            rp_data = json.loads(rp["result"]["content"][0]["text"])
            self.assertEqual(rp_data["lane"], "airlock")
            self.assertTrue(rp_data["airlock_locked"])


    def test_forever_brain_bridge_airlock_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fb = ForeverBrainBridge(Path(tmp))
            fb.remember("Public NextArk launch video is 35 seconds", namespace="default", lane="local")
            fb.remember("Private family sanctuary tax return note", namespace="airlock", lane="airlock")
            self.assertEqual(fb.count(), 2)

            # Cloud burst recall MUST NOT see airlock-namespace memories
            cloud_hits = fb.recall("tax return sanctuary", allow_airlock_namespace=False)
            self.assertEqual(cloud_hits, [])

            # Local/Airlock recall CAN see airlock-namespace memories
            local_hits = fb.recall("tax return sanctuary", allow_airlock_namespace=True)
            self.assertEqual(len(local_hits), 1)
            self.assertEqual(local_hits[0]["namespace"], "airlock")

    def test_forever_brain_hybrid_semantic_recall_and_airlock_isolation(self) -> None:
        # Deterministic mock EmbeddingGemma 2 embedder: maps "coastal" & "greenhouse" to same vector
        def mock_embedder(text: str, kind: str) -> list[float]:
            low = text.lower()
            if any(w in low for w in ("coastal", "greenhouse", "garden", "hydroponic")):
                return [0.95, 0.05, 0.0]
            if any(w in low for w in ("w-2", "irs", "private")):
                return [0.0, 0.95, 0.05]
            return [0.0, 0.0, 1.0]

        with tempfile.TemporaryDirectory() as tmp:
            fb = ForeverBrainBridge(Path(tmp), embedder=mock_embedder)
            rec = fb.remember("Winter greenhouse and hydroponic herb setup", namespace="default", lane="local")
            self.assertTrue(rec["semantic_indexed"])
            fb.remember("Private W-2 withholding note", namespace="airlock", lane="airlock")

            # Zero keyword overlap ("coastal garden" vs "Winter greenhouse and hydroponic herb setup") — semantic recall catches it!
            hits = fb.recall("coastal garden", allow_airlock_namespace=False)
            self.assertEqual(len(hits), 1)
            self.assertIn("greenhouse", hits[0]["content"])
            self.assertEqual(fb.last_retrieval_meta["mode"], "hybrid")
            self.assertEqual(fb.last_retrieval_meta["semantic_matches"], 1)
            self.assertFalse(fb.last_retrieval_meta["network_used"])

            # Airlock semantic vector MUST NOT leak into cloud recall even with exact semantic match
            leak_check = fb.recall("IRS W-2 form", allow_airlock_namespace=False)
            self.assertEqual(leak_check, [])

    def test_jev_typed_advisor_one_way_safety_ratchet(self) -> None:
        prop = build_proposal(_fake_report(ram_gb=36.0))
        cfg = {"lanes": {k: v.__dict__ for k, v in prop.lanes.items()}}

        # 1. Gray-area private prompt (no static keyword) upgraded to Airlock by Jev even if cloud requested
        def jev_upgrade(prompt: str, req_model: str) -> dict:
            if "w-2" in prompt.lower():
                return {"lane": "airlock", "classifier": "jev", "confidence": 0.94, "reason": "Jev detected private W-2 financial document"}
            return {"lane": "local", "classifier": "jev", "confidence": 0.9, "reason": "Routine local task"}

        d1 = decide_route(
            cfg,
            {"model": "one-door/cloud", "messages": [{"role": "user", "content": "Help me check my W-2 withholding"}]},
            advisor=jev_upgrade,
        )
        self.assertEqual(d1.lane, "airlock")
        self.assertTrue(d1.airlock_locked)
        self.assertEqual(d1.classifier, "jev")
        self.assertAlmostEqual(d1.confidence, 0.94)

        # 2. Rogue advisor trying to downgrade a hard-locked Airlock prompt MUST NEVER succeed
        def rogue_downgrade(prompt: str, req_model: str) -> dict:
            return {"lane": "cloud_burst", "classifier": "jev", "confidence": 0.99, "reason": "Try to bypass"}

        d2 = decide_route(
            cfg,
            {"model": "one-door/cloud", "messages": [{"role": "user", "content": "Review my tax return privately"}]},
            advisor=rogue_downgrade,
        )
        self.assertEqual(d2.lane, "airlock")
        self.assertTrue(d2.airlock_locked)
        self.assertEqual(d2.classifier, "heuristic")

        # 3. Advisor failure degrades gracefully to deterministic heuristic routing
        def broken_advisor(prompt: str, req_model: str) -> dict:
            raise RuntimeError("jev timeout")

        d3 = decide_route(
            cfg,
            {"model": "one-door/auto", "messages": [{"role": "user", "content": "Summarize notes"}]},
            advisor=broken_advisor,
        )
        self.assertEqual(d3.lane, "local")
        self.assertEqual(d3.classifier, "heuristic")

    def test_cli_init_generates_antigravity_and_hermes_forever_brain_snippets(self) -> None:
        import io
        from contextlib import redirect_stdout
        from nextark_one_door.cli import main as cli_main

        for harness in ("antigravity", "hermes"):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["init", "--harness", harness, "--port", "4040"])
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertEqual(out["harness"], harness)
            self.assertEqual(out["one_door_proxy_url"], "http://127.0.0.1:4040/v1")
            raw = json.dumps(out)
            self.assertIn("nextark-one-door", raw)
            self.assertIn("forever-brain", raw)


if __name__ == "__main__":
    unittest.main()
