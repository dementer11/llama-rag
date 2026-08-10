from __future__ import annotations

import csv
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timezone
from functools import lru_cache
from io import StringIO
from pathlib import Path
from typing import Any

import psutil

from .config import DATA_DIR


STARTED_AT = time.time()
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
VISIBLE_ENV = (
    "OCR_ENGINE", "PADDLE_DEVICE", "OCR_MODEL_DTYPE", "CUDA_VISIBLE_DEVICES",
    "OCR_PHYSICAL_GPU_INDEX", "OCR_DPI", "OCR_CUDA_MEMORY_LIMIT_MB",
    "OCR_PRELOAD_MODEL", "PADDLE_PIPELINE_VERSION", "SUMMARY_ENABLED",
    "SUMMARY_LLM_DEVICE", "SUMMARY_LLM_PHYSICAL_GPU_INDEX",
)


def _number(value: str) -> int | float | str | None:
    value = value.strip()
    if not value or value.upper() in {"-", "N/A", "[N/A]", "NOT SUPPORTED"}:
        return None
    try:
        number = float(value)
        return int(number) if number.is_integer() else number
    except ValueError:
        return value


@lru_cache(maxsize=1)
def _nvidia_smi() -> str | None:
    direct = shutil.which("nvidia-smi.exe") or shutil.which("nvidia-smi")
    if direct:
        return direct
    driver_store = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "DriverStore" / "FileRepository"
    try:
        return str(next(driver_store.glob("nv*/nvidia-smi.exe")))
    except (StopIteration, OSError):
        return None


def _csv_query(arguments: list[str], fields: list[str]) -> tuple[list[dict[str, Any]], str | None]:
    executable = _nvidia_smi()
    if not executable:
        return [], "nvidia-smi не найден"
    try:
        result = subprocess.run(
            [executable, *arguments], capture_output=True, text=True, timeout=8,
            creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace",
        )
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"
    if result.returncode != 0:
        return [], (result.stderr or result.stdout).strip()[-1000:]
    rows: list[dict[str, Any]] = []
    for values in csv.reader(StringIO(result.stdout)):
        if len(values) != len(fields):
            continue
        rows.append({field: _number(value) for field, value in zip(fields, values)})
    return rows, None


def _raw_nvidia(arguments: list[str]) -> tuple[str, str | None]:
    executable = _nvidia_smi()
    if not executable:
        return "", "nvidia-smi не найден"
    try:
        result = subprocess.run(
            [executable, *arguments], capture_output=True, text=True, timeout=8,
            creationflags=CREATE_NO_WINDOW, encoding="utf-8", errors="replace",
        )
    except Exception as exc:
        return "", f"{type(exc).__name__}: {exc}"
    if result.returncode != 0:
        return "", (result.stderr or result.stdout).strip()[-1000:]
    return result.stdout, None


def _monitor_rows(output: str, fields: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        values = stripped.split(None, len(fields) - 1)
        if len(values) != len(fields):
            continue
        rows.append({field: _number(value) for field, value in zip(fields, values)})
    return rows


def _named_monitor_rows(
    output: str,
    names: dict[str, str],
    fallback_fields: list[str],
) -> list[dict[str, Any]]:
    """Parse dmon/pmon across NVIDIA driver generations.

    GRID 461.x omits newer JPEG/OFA columns while current drivers include them.
    Reading the emitted header keeps both layouts usable.
    """
    header: list[str] | None = None
    rows: list[dict[str, Any]] = []
    for line in output.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            tokens = stripped.lstrip("#").strip().lower().split()
            if tokens and tokens[0] == "gpu" and not any(token in {"idx", "w", "c", "%"} for token in tokens[1:]):
                header = [names.get(token, token) for token in tokens]
            continue
        fields = header or fallback_fields
        values = stripped.split(None, len(fields) - 1)
        if len(values) != len(fields):
            continue
        rows.append({field: _number(value) for field, value in zip(fields, values)})
    return rows


def _service_roles() -> dict[int, tuple[str, str | None]]:
    roles: dict[int, tuple[str, str | None]] = {}
    labels = {
        "ocr": ("Распознавание OCR", "PaddleOCR-VL-1.6"),
        "llama": ("Аналитический обзор", "Qwen3.5-4B Q5_K_M"),
        "summary": ("API аналитического обзора", None),
        "debug": ("Диагностика", None),
        "mail": ("Почтовый шлюз", None),
    }
    try:
        import json

        status = json.loads((DATA_DIR / "native-status.json").read_text(encoding="utf-8"))
        for name, pid in (status.get("processes") or {}).items():
            if isinstance(pid, int) and name in labels:
                roles[pid] = labels[name]
    except (OSError, ValueError, TypeError):
        pass
    return roles


def _gpu_process_details(pid: Any, process_name: Any, roles: dict[int, tuple[str, str | None]]) -> dict[str, Any]:
    try:
        numeric_pid = int(pid)
    except (TypeError, ValueError):
        numeric_pid = -1
    role, model = roles.get(numeric_pid, ("Системный или сторонний процесс", None))
    cpu_pct: float | None = None
    ram_bytes: int | None = None
    resolved_name = str(process_name or "")
    try:
        process = psutil.Process(numeric_pid)
        resolved_name = process.name() or resolved_name
        command = " ".join(process.cmdline()).lower()
        if numeric_pid not in roles:
            if "llama-server" in command or resolved_name.lower() == "llama-server.exe":
                role, model = "Аналитический обзор", "Qwen3.5-4B Q5_K_M"
            elif "ocr_app.main" in command:
                role, model = "Распознавание OCR", "PaddleOCR-VL-1.6"
            elif "summary_app.main" in command:
                role = "API аналитического обзора"
            elif "mail_gateway.main" in command:
                role = "Почтовый шлюз"
        cpu_pct = process.cpu_percent(interval=None)
        ram_bytes = process.memory_info().rss
    except (psutil.Error, OSError):
        pass
    return {
        "component": role,
        "model": model,
        "is_service": role != "Системный или сторонний процесс",
        "process_name": resolved_name,
        "cpu_pct": cpu_pct,
        "ram_bytes": ram_bytes,
    }


def gpu_status() -> dict[str, Any]:
    fields = [
        "index", "uuid", "name", "driver_version", "memory_total_mb",
        "memory_used_mb", "memory_free_mb", "gpu_util_pct", "memory_util_pct",
        "temperature_c", "power_draw_w", "power_limit_w", "clock_sm_mhz",
        "clock_memory_mhz", "pstate",
    ]
    query = "index,uuid,name,driver_version,memory.total,memory.used,memory.free,utilization.gpu,utilization.memory,temperature.gpu,power.draw,power.limit,clocks.sm,clocks.mem,pstate"
    gpus, error = _csv_query([f"--query-gpu={query}", "--format=csv,noheader,nounits"], fields)
    extra_fields = [
        "index", "bus_id", "serial", "vbios_version", "fan_speed_pct",
        "encoder_util_pct", "decoder_util_pct", "clock_graphics_mhz",
        "clock_video_mhz", "pcie_gen_current", "pcie_gen_max",
        "pcie_width_current", "pcie_width_max", "compute_mode", "ecc_mode",
    ]
    extra_query = (
        "index,pci.bus_id,serial,vbios_version,fan.speed,utilization.encoder,"
        "utilization.decoder,clocks.gr,clocks.video,pcie.link.gen.current,"
        "pcie.link.gen.max,pcie.link.width.current,pcie.link.width.max,"
        "compute_mode,ecc.mode.current"
    )
    extras, extra_error = _csv_query(
        [f"--query-gpu={extra_query}", "--format=csv,noheader,nounits"], extra_fields
    )
    extras_by_index = {str(row.get("index")): row for row in extras}

    dmon_fields = [
        "index", "power_draw_w", "temperature_c", "memory_temperature_c",
        "sm_util_pct", "memory_controller_util_pct", "encoder_util_pct",
        "decoder_util_pct", "jpeg_util_pct", "ofa_util_pct", "clock_memory_mhz",
        "clock_sm_mhz", "power_violation_pct", "thermal_violation", "memory_used_mb",
        "bar1_used_mb", "cc_protected_memory_mb", "ecc_sbe", "ecc_dbe",
        "pcie_replay_errors", "pcie_rx_mb_s", "pcie_tx_mb_s",
    ]
    dmon_output, dmon_error = _raw_nvidia(["dmon", "-c", "1", "-s", "pucvmet"])
    dmon_names = {
        "gpu": "index", "pwr": "power_draw_w", "gtemp": "temperature_c",
        "mtemp": "memory_temperature_c", "sm": "sm_util_pct",
        "mem": "memory_controller_util_pct", "enc": "encoder_util_pct",
        "dec": "decoder_util_pct", "jpg": "jpeg_util_pct",
        "jpeg": "jpeg_util_pct", "ofa": "ofa_util_pct",
        "mclk": "clock_memory_mhz", "pclk": "clock_sm_mhz",
        "pviol": "power_violation_pct", "tviol": "thermal_violation",
        "fb": "memory_used_mb", "bar1": "bar1_used_mb",
        "ccpm": "cc_protected_memory_mb", "sbecc": "ecc_sbe",
        "dbecc": "ecc_dbe", "pci": "pcie_replay_errors",
        "rxpci": "pcie_rx_mb_s", "txpci": "pcie_tx_mb_s",
    }
    dmon_by_index = {
        str(row.get("index")): row
        for row in _named_monitor_rows(dmon_output, dmon_names, dmon_fields)
    }
    for gpu in gpus:
        index = str(gpu.get("index"))
        gpu.update(extras_by_index.get(index) or {})
        gpu.update({key: value for key, value in (dmon_by_index.get(index) or {}).items() if key != "index"})

    process_fields = ["gpu_uuid", "pid", "process_name", "used_memory_mb"]
    processes, process_error = _csv_query(
        ["--query-compute-apps=gpu_uuid,pid,process_name,used_gpu_memory", "--format=csv,noheader,nounits"],
        process_fields,
    )
    pmon_fields = [
        "gpu_index", "pid", "type", "sm_util_pct", "memory_controller_util_pct",
        "encoder_util_pct", "decoder_util_pct", "jpeg_util_pct", "ofa_util_pct",
        "used_memory_mb", "cc_protected_memory_mb", "process_name",
    ]
    pmon_output, pmon_error = _raw_nvidia(["pmon", "-c", "1", "-s", "um"])
    pmon_names = {
        "gpu": "gpu_index", "pid": "pid", "type": "type",
        "sm": "sm_util_pct", "mem": "memory_controller_util_pct",
        "enc": "encoder_util_pct", "dec": "decoder_util_pct",
        "jpg": "jpeg_util_pct", "jpeg": "jpeg_util_pct",
        "ofa": "ofa_util_pct", "fb": "used_memory_mb",
        "ccpm": "cc_protected_memory_mb", "command": "process_name",
    }
    pmon = _named_monitor_rows(pmon_output, pmon_names, pmon_fields)
    compute_by_pid = {str(row.get("pid")): row for row in processes}
    roles = _service_roles()
    merged_processes: list[dict[str, Any]] = []
    seen: set[str] = set()
    uuid_to_index = {str(gpu.get("uuid")): gpu.get("index") for gpu in gpus}
    for process in pmon:
        key = str(process.get("pid"))
        compute = compute_by_pid.get(key) or {}
        process["gpu_uuid"] = compute.get("gpu_uuid")
        if process.get("used_memory_mb") is None:
            process["used_memory_mb"] = compute.get("used_memory_mb")
        process.update(_gpu_process_details(process.get("pid"), process.get("process_name"), roles))
        merged_processes.append(process)
        seen.add(key)
    for process in processes:
        key = str(process.get("pid"))
        if key in seen:
            continue
        process["gpu_index"] = uuid_to_index.get(str(process.get("gpu_uuid")))
        process.update(_gpu_process_details(process.get("pid"), process.get("process_name"), roles))
        merged_processes.append(process)
    merged_processes.sort(key=lambda item: (not bool(item.get("is_service")), int(item.get("gpu_index") or 0), int(item.get("pid") or 0)))
    return {
        "devices": gpus,
        "processes": merged_processes,
        "error": error,
        "extra_error": extra_error,
        "dmon_error": dmon_error,
        "process_error": process_error,
        "pmon_error": pmon_error,
    }


def _process_row(process: psutil.Process) -> dict[str, Any] | None:
    try:
        with process.oneshot():
            memory = process.memory_info()
            return {
                "pid": process.pid,
                "name": process.name(),
                "status": process.status(),
                "cpu_pct": process.cpu_percent(interval=None),
                "rss_bytes": memory.rss,
                "vms_bytes": memory.vms,
                "threads": process.num_threads(),
                "started_at": datetime.fromtimestamp(process.create_time(), timezone.utc).isoformat(),
            }
    except (psutil.Error, OSError):
        return None


def process_status() -> dict[str, Any]:
    current = psutil.Process()
    family: dict[int, psutil.Process] = {current.pid: current}
    try:
        parent = current.parent()
        if parent:
            family[parent.pid] = parent
            for child in parent.children(recursive=True):
                family[child.pid] = child
    except psutil.Error:
        pass

    status_path = DATA_DIR / "native-status.json"
    try:
        import json

        native_status = json.loads(status_path.read_text(encoding="utf-8"))
        service_pids = [native_status.get("supervisor_pid"), *(native_status.get("processes") or {}).values()]
        for pid in service_pids:
            if not isinstance(pid, int):
                continue
            process = psutil.Process(pid)
            family[pid] = process
            for child in process.children(recursive=True):
                family[child.pid] = child
    except (OSError, ValueError, TypeError, psutil.Error):
        pass

    # The diagnostics site is a separate process, so the regular parent/child
    # tree does not include the installed OCR and llama.cpp services. Discover
    # the rest by stable installation paths and executable names. Command lines
    # are used only for matching and are never returned to the browser.
    for process in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = str(process.info.get("name") or "").lower()
            command = " ".join(process.info.get("cmdline") or []).lower()
            is_documentum = (
                "konturnativeocr" in command
                or "srv-ocr-pdf" in command
                or name == "llama-server.exe"
            )
            if is_documentum:
                family[process.pid] = process
        except (psutil.Error, OSError):
            continue
    services = [row for process in family.values() if (row := _process_row(process))]
    services.sort(key=lambda item: item["pid"])

    top: list[dict[str, Any]] = []
    for process in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            memory = process.info.get("memory_info")
            top.append({"pid": process.info["pid"], "name": process.info.get("name"), "rss_bytes": memory.rss if memory else 0})
        except (psutil.Error, OSError):
            continue
    top.sort(key=lambda item: item["rss_bytes"], reverse=True)
    return {"service_family": services, "top_memory": top[:15]}


def system_status() -> dict[str, Any]:
    memory = psutil.virtual_memory()
    swap = psutil.swap_memory()
    disk = psutil.disk_usage(str(DATA_DIR.anchor or DATA_DIR))
    cpu_frequency = psutil.cpu_freq()
    network = psutil.net_io_counters()
    disk_io = psutil.disk_io_counters()
    return {
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "pid": os.getpid(),
        "started_at": datetime.fromtimestamp(STARTED_AT, timezone.utc).isoformat(),
        "uptime_seconds": round(time.time() - STARTED_AT, 1),
        "boot_time": datetime.fromtimestamp(psutil.boot_time(), timezone.utc).isoformat(),
        "cpu": {
            "physical_cores": psutil.cpu_count(logical=False),
            "logical_cores": psutil.cpu_count(logical=True),
            "usage_pct": psutil.cpu_percent(interval=0.08),
            "per_core_pct": psutil.cpu_percent(interval=None, percpu=True),
            "frequency_mhz": round(cpu_frequency.current, 1) if cpu_frequency else None,
        },
        "memory": {"total_bytes": memory.total, "used_bytes": memory.used, "available_bytes": memory.available, "usage_pct": memory.percent},
        "swap": {"total_bytes": swap.total, "used_bytes": swap.used, "usage_pct": swap.percent},
        "disk": {"path": str(DATA_DIR), "total_bytes": disk.total, "used_bytes": disk.used, "free_bytes": disk.free, "usage_pct": disk.percent},
        "network": {"sent_bytes": network.bytes_sent, "received_bytes": network.bytes_recv, "sent_packets": network.packets_sent, "received_packets": network.packets_recv},
        "disk_io": None if disk_io is None else {"read_bytes": disk_io.read_bytes, "write_bytes": disk_io.write_bytes, "read_count": disk_io.read_count, "write_count": disk_io.write_count},
    }


def log_status(lines: int = 120) -> list[dict[str, Any]]:
    log_dir = DATA_DIR / "logs"
    result: list[dict[str, Any]] = []
    try:
        paths = sorted(log_dir.glob("*.log"))
    except OSError:
        paths = []
    for path in paths:
        try:
            stat = path.stat()
            read_size = min(stat.st_size, 512 * 1024)
            with path.open("rb") as stream:
                if read_size < stat.st_size:
                    stream.seek(-read_size, os.SEEK_END)
                chunk = stream.read(read_size)
            content = chunk.decode("utf-8", errors="replace").splitlines()
            result.append({
                "name": path.name,
                "size_bytes": stat.st_size,
                "updated_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                "tail": content[-lines:],
            })
        except OSError as exc:
            result.append({"name": path.name, "error": str(exc), "tail": []})
    return result


def _public_jobs(jobs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = ("id", "filename", "status", "stage", "progress", "current_page", "completed_pages", "page_count", "size", "created_at", "updated_at", "processing_seconds", "error")
    return [{key: job.get(key) for key in keys} for job in jobs]


def build_debug_status(ocr: dict[str, Any], summary: dict[str, Any], queue_size: int, jobs: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "system": system_status(),
        "gpu": gpu_status(),
        "services": {"ocr": ocr, "summary": summary, "ocr_queue": queue_size},
        "processes": process_status(),
        "jobs": _public_jobs(jobs),
        "environment": {name: os.getenv(name) for name in VISIBLE_ENV},
        "logs": log_status(),
    }
