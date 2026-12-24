"""Resource monitoring and limits.

Samples CPU, memory, disk and (when present) GPU usage of the host and of this process, and enforces the limits in
``resources``: a stage asks ``check()`` before heavy work and receives a verdict (``ok``, ``throttle`` with a
reason, or ``stop``). The trainer uses ``memory_ok`` to shrink its batch before memory runs out, and the scheduler
records every sample as telemetry for the dashboard.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any

import psutil

from ..common.logging import get_logger

log = get_logger("resources")


class ResourceLimitExceeded(RuntimeError):
    pass


@dataclass
class ResourceSample:
    at: float
    cpu_percent: float
    process_cpu_percent: float
    memory_fraction: float
    process_rss_bytes: int
    disk_free_bytes: int
    gpu: list[dict[str, Any]] = field(default_factory=list)
    threads: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Verdict:
    status: str  # ok | throttle | stop
    reasons: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "ok"


class ResourceMonitor:
    def __init__(self, config: Any, workspace: str) -> None:
        self.cfg = config
        self.workspace = workspace
        self.process = psutil.Process(os.getpid())
        self.process.cpu_percent(None)
        psutil.cpu_percent(None)
        self.history: list[ResourceSample] = []
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @staticmethod
    def gpu_stats() -> list[dict[str, Any]]:
        try:
            import torch

            if not torch.cuda.is_available():
                return []
            out = []
            for i in range(torch.cuda.device_count()):
                free, total = torch.cuda.mem_get_info(i)
                try:  # compute utilisation needs NVML (pynvml); report None rather than guess without it
                    utilisation: float | None = float(torch.cuda.utilization(i))
                except Exception:  # noqa: BLE001
                    utilisation = None
                out.append({"index": i, "name": torch.cuda.get_device_name(i), "memory_total": total,
                            "memory_used": total - free, "memory_fraction": (total - free) / total,
                            "allocated": torch.cuda.memory_allocated(i), "utilisation_percent": utilisation})
            return out
        except Exception:  # noqa: BLE001 - telemetry must never fail a stage
            return []

    def sample(self) -> ResourceSample:
        vm = psutil.virtual_memory()
        disk = shutil.disk_usage(self.workspace if os.path.exists(self.workspace) else "/")
        s = ResourceSample(time.time(), psutil.cpu_percent(None), self.process.cpu_percent(None),
                           vm.percent / 100.0, self.process.memory_info().rss, disk.free, self.gpu_stats(),
                           self.process.num_threads())
        with self._lock:
            self.history.append(s)
            del self.history[:-720]
        return s

    def check(self) -> Verdict:
        s = self.sample()
        reasons = []
        status = "ok"
        if s.memory_fraction > self.cfg.max_memory_fraction:
            reasons.append(f"memory {s.memory_fraction:.0%} > {self.cfg.max_memory_fraction:.0%}")
            status = "throttle"
        if s.disk_free_bytes < self.cfg.min_free_disk_gb * 1e9:
            reasons.append(f"free disk {s.disk_free_bytes / 1e9:.2f} GB < {self.cfg.min_free_disk_gb} GB")
            status = "stop"
        for g in s.gpu:
            if g["memory_fraction"] > self.cfg.max_gpu_memory_fraction:
                reasons.append(f"GPU {g['index']} memory {g['memory_fraction']:.0%}")
                status = "throttle" if status == "ok" else status
        return Verdict(status, reasons)

    def memory_ok(self) -> bool:
        return self.check().status == "ok"

    def require(self) -> None:
        verdict = self.check()
        if verdict.status == "stop":
            raise ResourceLimitExceeded("; ".join(verdict.reasons))

    def start(self, interval: float = 10.0) -> None:
        if self._thread is not None:
            return

        def loop() -> None:
            while not self._stop.wait(interval):
                self.sample()

        self._thread = threading.Thread(target=loop, name="resource-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def summary(self) -> dict[str, Any]:
        with self._lock:
            hist = list(self.history)
        if not hist:
            hist = [self.sample()]
        last = hist[-1]
        return {"latest": last.to_dict(), "samples": len(hist),
                "peak_memory_fraction": max(h.memory_fraction for h in hist),
                "peak_process_rss_bytes": max(h.process_rss_bytes for h in hist),
                "mean_cpu_percent": sum(h.cpu_percent for h in hist) / len(hist),
                "cpu_count": psutil.cpu_count(), "memory_total_bytes": psutil.virtual_memory().total}
