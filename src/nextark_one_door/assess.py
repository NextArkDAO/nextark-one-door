"""Read-only hardware & local/cloud AI ecosystem assessment (Step 1: Assess).

Never mutates files, never starts services, and never prints secret values —
only checks whether provider env vars are set (boolean presence).
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class HardwareProfile:
    os_name: str
    os_version: str
    arch: str
    chip_name: str
    is_apple_silicon: bool
    cpu_cores: int
    ram_gb: float
    disk_free_gb: float
    gpu_summary: str
    tier: str  # "light" (<16GB), "mid" (16-31GB), "pro" (32-63GB), "studio" (64GB+)


@dataclass
class LocalRuntimeStatus:
    name: str
    installed: bool
    running: bool
    endpoint: Optional[str] = None
    models: List[str] = field(default_factory=list)


@dataclass
class AssessmentReport:
    schema_version: str
    assessed_at: str
    hostname: str
    hardware: HardwareProfile
    local_runtimes: List[LocalRuntimeStatus]
    forever_brain_detected: bool
    forever_brain_paths: List[str]
    cloud_ecosystems_configured: Dict[str, bool]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _run_cmd(cmd: List[str], timeout: float = 3.0) -> str:
    try:
        out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=timeout, text=True)
        return out.strip()
    except Exception:
        return ""


def _probe_json_endpoint(url: str, timeout: float = 1.5) -> Optional[Dict[str, Any]]:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, headers={"User-Agent": "NextArk-One-Door/0.1"})
        with opener.open(req, timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception:
        return None
    return None


def classify_hardware_tier(ram_gb: float) -> str:
    if ram_gb >= 64:
        return "studio"
    if ram_gb >= 32:
        return "pro"
    if ram_gb >= 16:
        return "mid"
    return "light"


def detect_hardware() -> HardwareProfile:
    sys_name = platform.system()
    arch = platform.machine()
    cpu_cores = os.cpu_count() or 1
    ram_gb = 0.0
    chip_name = platform.processor() or arch
    gpu_summary = "Integrated / CPU"
    is_apple_silicon = False

    if sys_name == "Darwin":
        mem_str = _run_cmd(["sysctl", "-n", "hw.memsize"])
        if mem_str.isdigit():
            ram_gb = round(int(mem_str) / (1024 ** 3), 1)
        brand = _run_cmd(["sysctl", "-n", "machdep.cpu.brand_string"])
        if brand:
            chip_name = brand
        is_apple_silicon = arch == "arm64" or "Apple" in chip_name
        if is_apple_silicon:
            gpu_summary = f"Apple Silicon Unified Memory ({ram_gb:.0f} GB shared Metal GPU)"
    elif sys_name == "Linux":
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        ram_gb = round(kb / (1024 ** 2), 1)
                        break
        except Exception:
            pass
        nv = _run_cmd(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"])
        if nv:
            gpu_summary = nv.splitlines()[0].strip()

    disk_free_gb = round(shutil.disk_usage(Path.home()).free / (1024 ** 3), 1)
    return HardwareProfile(
        os_name=sys_name,
        os_version=platform.release(),
        arch=arch,
        chip_name=chip_name,
        is_apple_silicon=is_apple_silicon,
        cpu_cores=cpu_cores,
        ram_gb=ram_gb,
        disk_free_gb=disk_free_gb,
        gpu_summary=gpu_summary,
        tier=classify_hardware_tier(ram_gb),
    )


def detect_local_runtimes(probe_network: bool = True) -> List[LocalRuntimeStatus]:
    runtimes: List[LocalRuntimeStatus] = []

    # 1. Ollama
    ollama_bin = shutil.which("ollama") is not None
    ollama_models: List[str] = []
    ollama_running = False
    if probe_network:
        tags = _probe_json_endpoint("http://127.0.0.1:11434/api/tags")
        if tags and isinstance(tags.get("models"), list):
            ollama_running = True
            ollama_models = [str(m.get("name", "")) for m in tags["models"] if m.get("name")]
    runtimes.append(
        LocalRuntimeStatus(
            name="ollama",
            installed=ollama_bin or ollama_running,
            running=ollama_running,
            endpoint="http://127.0.0.1:11434/v1",
            models=ollama_models,
        )
    )

    # 2. MLX / mlx-lm (Apple Silicon native)
    mlx_bin = shutil.which("mlx_lm.server") is not None or shutil.which("mlx_lm") is not None
    mlx_running = False
    mlx_models: List[str] = []
    if probe_network:
        for port in (8080, 11435):
            data = _probe_json_endpoint(f"http://127.0.0.1:{port}/v1/models")
            if data and isinstance(data.get("data"), list):
                mlx_running = True
                mlx_models = [str(m.get("id", "")) for m in data["data"] if m.get("id")]
                break
    runtimes.append(
        LocalRuntimeStatus(
            name="mlx",
            installed=mlx_bin or mlx_running,
            running=mlx_running,
            endpoint="http://127.0.0.1:8080/v1",
            models=mlx_models,
        )
    )

    # 3. LM Studio
    lms_running = False
    lms_models: List[str] = []
    if probe_network:
        data = _probe_json_endpoint("http://127.0.0.1:1234/v1/models")
        if data and isinstance(data.get("data"), list):
            lms_running = True
            lms_models = [str(m.get("id", "")) for m in data["data"] if m.get("id")]
    runtimes.append(
        LocalRuntimeStatus(
            name="lmstudio",
            installed=lms_running or Path("/Applications/LM Studio.app").exists(),
            running=lms_running,
            endpoint="http://127.0.0.1:1234/v1",
            models=lms_models,
        )
    )

    return runtimes


def detect_forever_brain() -> tuple[bool, List[str]]:
    candidates = [
        Path.home() / ".forever-brain",
        Path.home() / "nextark" / "cypher-brain",
        Path.home() / ".gemini" / "config" / "plugins" / "nextark-forever-brain",
    ]
    found = [str(p) for p in candidates if p.exists()]
    if shutil.which("forever-brain-mcp"):
        found.append(shutil.which("forever-brain-mcp") or "forever-brain-mcp")
    return (len(found) > 0), found


def detect_cloud_ecosystems() -> Dict[str, bool]:
    """Boolean presence ONLY — never inspects or returns key material."""
    return {
        "google_gemini": bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")),
        "openai": bool(os.environ.get("OPENAI_API_KEY")),
        "anthropic": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "deepseek": bool(os.environ.get("DEEPSEEK_API_KEY")),
        "openrouter": bool(os.environ.get("OPENROUTER_API_KEY")),
    }


def run_assessment(probe_network: bool = True) -> AssessmentReport:
    hw = detect_hardware()
    runtimes = detect_local_runtimes(probe_network=probe_network)
    fb_ok, fb_paths = detect_forever_brain()
    clouds = detect_cloud_ecosystems()
    return AssessmentReport(
        schema_version="0.1",
        assessed_at=datetime.now(timezone.utc).isoformat(),
        hostname=platform.node(),
        hardware=hw,
        local_runtimes=runtimes,
        forever_brain_detected=fb_ok,
        forever_brain_paths=fb_paths,
        cloud_ecosystems_configured=clouds,
    )
