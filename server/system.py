"""Host facts: GPUs (+ which processes consume them), disks, CPU/RAM/load.

Every parser is defensive — a missing/odd tool (e.g. no nvidia-smi) yields an
empty section with an error note, never a failed endpoint.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

INTERESTING_MOUNTS = ("/", "/trunk", "/trunk/ai", "/mnt/scratch", "/mnt/pve")


def _run(cmd: list[str], timeout: float = 8.0) -> str | None:
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, check=False
        )
        if proc.returncode != 0:
            return None
        return proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        return None


# --------------------------------------------------------------------------- #
# GPUs
# --------------------------------------------------------------------------- #

def _proc_cmdline(pid: int) -> str:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            raw = f.read().replace(b"\0", b" ").decode(errors="replace").strip()
        return raw or "(kernel thread)"
    except OSError:
        return "(unknown)"


def gpus() -> list[dict]:
    out = _run(
        [
            "nvidia-smi",
            "--query-gpu=index,name,uuid,memory.used,memory.total,utilization.gpu,"
            "temperature.gpu,power.draw",
            "--format=csv,noheader,nounits",
        ]
    )
    if out is None:
        return [{"error": "nvidia-smi unavailable"}]

    gpu_list: list[dict] = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 8:
            continue
        try:
            gpu_list.append(
                {
                    "index": int(parts[0]),
                    "name": parts[1],
                    "uuid": parts[2],
                    "mem_used_mb": float(parts[3]),
                    "mem_total_mb": float(parts[4]),
                    "util_pct": float(parts[5]),
                    "temp_c": float(parts[6]),
                    "power_w": float(parts[7]),
                    "procs": [],
                }
            )
        except ValueError:
            continue

    # processes consuming each GPU
    apps = _run(
        [
            "nvidia-smi",
            "--query-compute-apps=pid,process_name,used_memory,gpu_uuid",
            "--format=csv,noheader,nounits",
        ]
    )
    by_uuid = {g["uuid"]: g for g in gpu_list}
    if apps:
        for line in apps.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 4:
                continue
            try:
                pid, pname, mem, uuid_ = (
                    int(parts[0]),
                    parts[1],
                    float(parts[2]),
                    parts[3],
                )
            except ValueError:
                continue
            gpu = by_uuid.get(uuid_)
            if gpu is None:
                continue
            cmd = _proc_cmdline(pid)
            gpu["procs"].append(
                {
                    "pid": pid,
                    "process_name": pname,
                    "cmd": cmd[:200],
                    "mem_mb": mem,
                }
            )
    return gpu_list


# --------------------------------------------------------------------------- #
# Disks
# --------------------------------------------------------------------------- #

def disks() -> dict:
    mounts = []
    out = _run(["df", "-P", "-k"])
    if out:
        for line in out.strip().splitlines()[1:]:
            parts = line.split()
            if len(parts) < 6:
                continue
            fs, _size, _used, _avail, _pct, mount = parts[:6]
            if fs.startswith(("tmpfs", "devtmpfs", "squashfs", "overlay", "udev", "efivarfs")):
                continue
            try:
                size_kb, used_kb, avail_kb = int(_size), int(_used), int(_avail)
            except ValueError:
                continue
            interesting = any(
                mount == m or mount.startswith(m + "/") for m in INTERESTING_MOUNTS
            )
            mounts.append(
                {
                    "filesystem": fs,
                    "mount": mount,
                    "size_bytes": size_kb * 1024,
                    "used_bytes": used_kb * 1024,
                    "avail_bytes": avail_kb * 1024,
                    "use_pct": round(used_kb / size_kb * 100, 1) if size_kb else 0,
                    "interesting": interesting,
                }
            )
    mounts.sort(key=lambda m: (not m["interesting"], m["mount"]))

    tree = None
    blk = _run(["lsblk", "-J", "-o", "NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT"])
    if blk:
        try:
            tree = json.loads(blk).get("blockdevices", [])
        except ValueError:
            tree = None
    return {"mounts": mounts, "block_devices": tree}


def disk_usage_for(path: str) -> dict:
    """Free space on the filesystem holding `path` (used by download pre-checks).

    `path` may not exist yet (download target); statvfs on the nearest existing
    ancestor gives the same filesystem's stats.
    """
    probe = Path(path)
    while not probe.exists():
        parent = probe.parent
        if parent == probe:
            break
        probe = parent
    usage = shutil.disk_usage(str(probe))
    return {
        "total_bytes": usage.total,
        "used_bytes": usage.used,
        "free_bytes": usage.free,
        "free_gb": round(usage.free / 1e9, 1),
    }


# --------------------------------------------------------------------------- #
# CPU / RAM / load (cheap /proc reads — deep host metrics live in Grafana)
# --------------------------------------------------------------------------- #

def cpu_ram() -> dict:
    info: dict = {"cores": os.cpu_count()}
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            for line in f:
                if line.startswith("model name"):
                    info["model"] = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            mem = {}
            for line in f:
                key, _, rest = line.partition(":")
                if rest.strip().endswith("kB"):
                    mem[key.strip()] = int(rest.strip().split()[0]) * 1024
        info["mem_total_bytes"] = mem.get("MemTotal", 0)
        info["mem_available_bytes"] = mem.get("MemAvailable", 0)
        info["mem_used_pct"] = (
            round(
                (mem["MemTotal"] - mem["MemAvailable"]) / mem["MemTotal"] * 100, 1
            )
            if mem.get("MemTotal")
            else None
        )
    except (OSError, ValueError):
        pass
    try:
        with open("/proc/loadavg", encoding="utf-8") as f:
            parts = f.read().split()
        info["load"] = [float(x) for x in parts[:3]]
    except (OSError, ValueError):
        info["load"] = []
    return info


def system_snapshot() -> dict:
    return {
        "gpus": gpus(),
        "disks": disks(),
        "cpu_ram": cpu_ram(),
    }
