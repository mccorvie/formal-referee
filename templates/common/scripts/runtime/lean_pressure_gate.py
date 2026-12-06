#!/usr/bin/env python3
"""Start-time CPU & cgroup-aware memory pressure gate for `lean` compiler invocations.

Adapted from TauCetiProject/TauCetiWorker `docs/lean-pressure.md` (Apache-2.0).
Used behind `LAKE_OVERRIDE_LEAN=true` so Lake routes compilations through this gate:
  - Bypasses metadata probes (`--version`, `--print-prefix`, `--help`, `-v`).
  - Samples aggregate `/proc/stat` CPU use (< 90%) and effective RAM (bounding by any
    finite Linux cgroup-v2 ancestor `memory.max` / `memory.high`).
  - Reserves at least `2 * WORST_FILE_RSS_BYTES` (with a 60% floor), sleeping silently
    with random 1–5s jitter before `exec`ing the real `lean` binary.

    python3 scripts/runtime/lean_pressure_gate.py REAL_LEAN [LEAN_ARGS...]
"""
from __future__ import annotations

import math
import os
import random
import sys
import time
from pathlib import Path

BYPASS_FLAGS = {"--version", "-v", "--print-prefix", "--print-libdir", "--help", "-h"}
WORST_FILE_RSS_BYTES = int(os.environ.get("FR_WORST_FILE_RSS_BYTES", str(4 * 1024 ** 3)))
MAX_CPU_PCT = float(os.environ.get("FR_MAX_CPU_PCT", "90.0"))
DEBUG = os.environ.get("FR_LEAN_PRESSURE_DEBUG", "") == "1"


def read_cpu_ticks() -> tuple[int, int] | None:
    try:
        line = Path("/proc/stat").read_text(encoding="utf-8").splitlines()[0]
        parts = [int(x) for x in line.split()[1:]]
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        total = sum(parts)
        return total - idle, total
    except OSError:
        return None


def sample_cpu_pct() -> float | None:
    a = read_cpu_ticks()
    if a is None:
        return None
    time.sleep(random.uniform(0.2, 0.45))
    b = read_cpu_ticks()
    if b is None or b[1] <= a[1]:
        return None
    return 100.0 * (b[0] - a[0]) / (b[1] - a[1])


def cgroup_memory_limits() -> tuple[int | None, int | None]:
    """Return `(used_bytes, limit_bytes)` for the tightest finite cgroup-v2 ancestor, if any."""
    try:
        cg_lines = Path("/proc/self/cgroup").read_text(encoding="utf-8").splitlines()
        v2 = next((l.split(":", 2)[2] for l in cg_lines if l.startswith("0::")), None)
        if not v2:
            return None, None
        cur = Path("/sys/fs/cgroup") / v2.lstrip("/")
        best_limit: int | None = None
        best_used: int | None = None
        while True:
            for fname in ("memory.max", "memory.high"):
                p = cur / fname
                if p.is_file():
                    raw = p.read_text(encoding="utf-8").strip()
                    if raw.isdigit():
                        lim = int(raw)
                        if best_limit is None or lim < best_limit:
                            best_limit = lim
                            cur_file = cur / "memory.current"
                            if cur_file.is_file():
                                best_used = int(cur_file.read_text(encoding="utf-8").strip())
            if cur == Path("/sys/fs/cgroup") or cur.parent == cur:
                break
            cur = cur.parent
        return best_used, best_limit
    except (OSError, ValueError):
        return None, None


def sample_memory_pct() -> tuple[float | None, float]:
    """Return `(used_pct, threshold_pct)` combining host MemAvailable and cgroup limits."""
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            k, _, rest = line.partition(":")
            info[k] = int(rest.strip().split()[0]) * 1024
        host_total = info.get("MemTotal", 0)
        host_avail = info.get("MemAvailable", 0)
        if host_total <= 0:
            return None, 80.0
        host_used = host_total - host_avail
    except (OSError, ValueError):
        return None, 80.0

    cg_used, cg_limit = cgroup_memory_limits()
    if cg_limit is not None and cg_limit < host_total and cg_used is not None:
        eff_total = cg_limit
        eff_used = cg_used
    else:
        eff_total = host_total
        eff_used = host_used

    threshold = max(60.0, math.floor(100.0 - 200.0 * WORST_FILE_RSS_BYTES / eff_total) - 1.0)
    used_pct = 100.0 * eff_used / eff_total
    return used_pct, threshold


def is_metadata_probe(args: list[str]) -> bool:
    return any(a in BYPASS_FLAGS for a in args) or "--server" in args or "--worker" in args


def wait_for_capacity() -> None:
    while True:
        cpu = sample_cpu_pct()
        mem, thresh = sample_memory_pct()
        cpu_ok = cpu is None or cpu <= MAX_CPU_PCT
        mem_ok = mem is None or mem <= thresh
        if cpu_ok and mem_ok:
            return
        if DEBUG:
            print(
                f"[lean-pressure] waiting: cpu={cpu or 0:.1f}% (max {MAX_CPU_PCT:.0f}%), "
                f"mem={mem or 0:.1f}% (max {thresh:.0f}%)",
                file=sys.stderr,
            )
        time.sleep(random.uniform(1.0, 5.0))


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: lean_pressure_gate.py REAL_LEAN [ARGS...]", file=sys.stderr)
        return 2
    real_lean = argv[1]
    lean_args = argv[2:]
    if os.environ.get("FR_DISABLE_PRESSURE_GATE") != "1" and not is_metadata_probe(lean_args):
        wait_for_capacity()
    os.execv(real_lean, [real_lean, *lean_args])


if __name__ == "__main__":
    sys.exit(main(sys.argv))
