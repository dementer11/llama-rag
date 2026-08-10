from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / "python" / "python.exe"
APP = ROOT / "app"
DATA = Path(os.getenv("KONTUR_NATIVE_DATA", str(ROOT.parent / "data")))
LOGS = DATA / "logs"
PROFILE_PATH = ROOT / "profile.txt"
STATUS_PATH = DATA / "native-status.json"
STOP_PATH = DATA / "stop.signal"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(message: str) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}"
    print(line, flush=True)
    with (LOGS / "supervisor.log").open("a", encoding="utf-8") as stream:
        stream.write(line + "\n")


def health(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload = json.load(response)
        return payload.get("status") in {"ok", "ready"}
    except Exception:
        return False


def wait_health(url: str, seconds: int) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if STOP_PATH.exists():
            return False
        if health(url):
            return True
        time.sleep(1)
    return False


def find_nvidia_smi() -> str | None:
    discovered = shutil.which("nvidia-smi.exe")
    if discovered:
        return discovered
    windows = Path(os.environ.get("WINDIR", r"C:\Windows"))
    system_copy = windows / "System32" / "nvidia-smi.exe"
    if system_copy.is_file():
        return str(system_copy)
    driver_store = windows / "System32" / "DriverStore" / "FileRepository"
    try:
        return str(next(driver_store.glob("nv*/*nvidia-smi.exe")))
    except (OSError, StopIteration):
        return None


def query_gpu_memory_mib() -> dict[int, int]:
    executable = find_nvidia_smi()
    if not executable:
        log("Could not find nvidia-smi.exe")
        return {}
    try:
        result = subprocess.run(
            [
                executable,
                "--query-gpu=index,memory.used",
                "--format=csv,noheader,nounits",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:
        log(f"Could not query GPU memory: {exc}")
        return {}
    memory: dict[int, int] = {}
    for line in result.stdout.splitlines():
        fields = [field.strip() for field in line.split(",")]
        if len(fields) != 2:
            continue
        try:
            memory[int(fields[0])] = int(fields[1])
        except ValueError:
            continue
    return memory


def detect_qwen_gpu(
    before: dict[int, int], after: dict[int, int], llm_device: str
) -> int | None:
    if llm_device == "cpu" or not after:
        return None
    candidates = set(before) & set(after)
    if candidates:
        selected = max(candidates, key=lambda index: after[index] - before[index])
        if after[selected] - before[selected] < 256:
            return None
        return selected
    return max(after, key=after.get)


def find_vulkan_devices() -> list[str]:
    executable = ROOT / "llama-vulkan" / "llama-server.exe"
    try:
        result = subprocess.run(
            [str(executable), "--list-devices"],
            cwd=executable.parent,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:
        log(f"Vulkan probe failed: {exc}")
        return []
    devices = []
    for line in (result.stdout + "\n" + result.stderr).splitlines():
        match = re.match(r"\s*(Vulkan\d+):", line)
        if match:
            devices.append(match.group(1))
    return devices


def environment(
    profile: str,
    llm_device: str,
    ocr_gpu_index: int = 0,
    qwen_gpu_index: int | None = None,
) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_DATASETS_OFFLINE": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK": "True",
            "PADDLE_DISABLE_MODEL_SOURCE_CHECK": "True",
            "OCR_DATA_DIR": str(DATA),
            "OCR_ENGINE": "paddle",
            "OCR_PRELOAD_MODEL": "true",
            "OCR_DPI": "144",
            "OCR_MAX_UPLOAD_MB": "200",
            "OCR_MAX_PAGES": "500",
            "OCR_CUDA_MEMORY_LIMIT_MB": "14500",
            "PADDLE_PIPELINE_VERSION": "v1.6",
            "PADDLE_MODEL_PATH": str(ROOT / "models" / "PaddleOCR-VL-1.6"),
            "PADDLE_LAYOUT_MODEL_PATH": str(
                ROOT / "models" / "PP-DocLayoutV3_safetensors"
            ),
            "PADDLE_MODEL_REVISION": "cdc88f5feff0e4079e75863205053a68358e52f7",
            "PADDLE_LAYOUT_MODEL_REVISION": "97d101e6db2642e162a1d05392d1b0231c91033e",
            "SUMMARY_ENABLED": "true",
            "SUMMARY_SERVICE_URL": "http://127.0.0.1:8090",
            "SUMMARY_DATA_DIR": str(DATA),
            "SUMMARY_LLM_URL": "http://127.0.0.1:8000",
            "SUMMARY_LLM_MODEL": "Qwen_Qwen3.5-4B-Q5_K_M.gguf",
            "SUMMARY_LLM_DEVICE": llm_device,
            "SUMMARY_LLM_PHYSICAL_GPU_INDEX": (
                str(qwen_gpu_index) if qwen_gpu_index is not None else "cpu"
            ),
            "SUMMARY_CHUNK_CHARS": "8000",
            "SUMMARY_CHUNK_NOTE_TOKENS": "2200",
            "SUMMARY_EXECUTIVE_INPUT_CHARS": "24000",
            "SUMMARY_EXECUTIVE_TOKENS": "1200",
            "SUMMARY_MAX_SOURCE_CHARS": "3000000",
            "SUMMARY_FONT_PATH": r"C:\Windows\Fonts\arial.ttf",
            "SUMMARY_BOLD_FONT_PATH": r"C:\Windows\Fonts\arialbd.ttf",
            "OCR_PHYSICAL_GPU_INDEX": (
                str(ocr_gpu_index) if profile == "gpu" else "cpu"
            ),
        }
    )
    if profile == "gpu":
        env.update(
            {
                "CUDA_VISIBLE_DEVICES": str(ocr_gpu_index),
                "PADDLE_DEVICE": "gpu:0",
                "OCR_MODEL_DTYPE": "float16",
            }
        )
    else:
        env.update(
            {
                "CUDA_VISIBLE_DEVICES": "-1",
                "PADDLE_DEVICE": "cpu",
                "OCR_MODEL_DTYPE": "float32",
            }
        )
    return env


def start_process(name: str, command: list[str], env: dict[str, str]) -> subprocess.Popen:
    LOGS.mkdir(parents=True, exist_ok=True)
    stdout = (LOGS / f"{name}.log").open("ab", buffering=0)
    stderr = (LOGS / f"{name}.error.log").open("ab", buffering=0)
    process = subprocess.Popen(
        command,
        cwd=APP if command[0] == str(PYTHON) else Path(command[0]).parent,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        creationflags=CREATE_NO_WINDOW,
    )
    # Keep the Python file objects alive for as long as the child uses their
    # inherited Windows handles.
    process._kontur_log_streams = (stdout, stderr)  # type: ignore[attr-defined]
    log(f"Started {name}, PID {process.pid}")
    return process


def llama_command(force_cpu: bool = False, require_dual_vulkan: bool = False) -> tuple[list[str], str]:
    devices = [] if force_cpu else find_vulkan_devices()
    if require_dual_vulkan and len(devices) < 2:
        raise RuntimeError(
            f"GPU profile requires two Vulkan T4 devices; detected {len(devices)}"
        )
    model = ROOT / "models" / "Qwen3.5-4B-GGUF" / "Qwen_Qwen3.5-4B-Q5_K_M.gguf"
    common = [
        "--model",
        str(model),
        "--host",
        "127.0.0.1",
        "--port",
        "8000",
        "--ctx-size",
        "16384",
        "--parallel",
        "1",
        "--batch-size",
        "512",
        "--ubatch-size",
        "256",
        "--flash-attn",
        "off",
        "--cache-type-k",
        "q8_0",
        "--cache-type-v",
        "f16",
        "--reasoning",
        "off",
        "--jinja",
    ]
    if devices:
        device = devices[1] if len(devices) >= 2 else devices[0]
        executable = ROOT / "llama-vulkan" / "llama-server.exe"
        return (
            [
                str(executable),
                *common,
                "--n-gpu-layers",
                "99",
                "--device",
                device,
                "--fit",
                "on",
                "--fit-target",
                "2048",
                "--fit-ctx",
                "8192",
            ],
            device,
        )
    executable = ROOT / "llama-cpu" / "llama-server.exe"
    return [str(executable), *common, "--n-gpu-layers", "0"], "cpu"


def terminate(processes: list[subprocess.Popen]) -> None:
    for process in reversed(processes):
        if process.poll() is None:
            try:
                subprocess.run(
                    ["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=20,
                    creationflags=CREATE_NO_WINDOW,
                )
            except Exception:
                process.kill()


def run_stack(profile: str) -> None:
    processes: dict[str, subprocess.Popen] = {}
    gpu_memory_before = query_gpu_memory_mib()
    llama, llm_device = llama_command(require_dual_vulkan=profile == "gpu")
    env = environment(profile, llm_device)
    try:
        processes["llama"] = start_process("llama", llama, env)
        if not wait_health("http://127.0.0.1:8000/health", 180):
            if llm_device == "cpu":
                raise RuntimeError("Qwen CPU server did not become ready")
            if profile == "gpu":
                raise RuntimeError(
                    f"Qwen Vulkan server on {llm_device} did not become ready; "
                    "GPU profile forbids CPU fallback"
                )
            log(
                f"Qwen Vulkan server on {llm_device} did not become ready; "
                "falling back to CPU"
            )
            terminate(list(processes.values()))
            processes.clear()
            llama, llm_device = llama_command(force_cpu=True)
            env = environment(profile, llm_device)
            processes["llama"] = start_process("llama-cpu-fallback", llama, env)
            if not wait_health("http://127.0.0.1:8000/health", 300):
                raise RuntimeError("Qwen CPU fallback server did not become ready")
        gpu_memory_after = query_gpu_memory_mib()
        qwen_gpu_index = detect_qwen_gpu(
            gpu_memory_before, gpu_memory_after, llm_device
        )
        gpu_indices = sorted(gpu_memory_after or gpu_memory_before)
        if profile == "gpu" and len(gpu_indices) < 2:
            raise RuntimeError(
                f"GPU profile requires two NVIDIA devices; detected {len(gpu_indices)}"
            )
        if profile == "gpu" and qwen_gpu_index is None:
            raise RuntimeError("Could not identify the physical T4 used by Qwen")
        ocr_gpu_index = next(
            (index for index in gpu_indices if index != qwen_gpu_index), 0
        )
        env = environment(profile, llm_device, ocr_gpu_index, qwen_gpu_index)
        ocr_device = (
            f"CUDA physical-{ocr_gpu_index} as logical gpu:0"
            if profile == "gpu"
            else "CPU"
        )
        log(
            "Hardware placement: "
            f"Summary={llm_device}/physical-{qwen_gpu_index}; OCR={ocr_device}"
        )
        processes["summary"] = start_process(
                "summary",
                [
                    str(PYTHON),
                    "-m",
                    "uvicorn",
                    "summary_app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "8090",
                    "--workers",
                    "1",
                    "--no-access-log",
                ],
                env,
            )
        if not wait_health("http://127.0.0.1:8090/api/health", 60):
            raise RuntimeError("Summary API did not become ready")
        processes["ocr"] = start_process(
                "ocr",
                [
                    str(PYTHON),
                    "-m",
                    "uvicorn",
                    "ocr_app.main:app",
                    "--host",
                    "0.0.0.0",
                    "--port",
                    "8080",
                    "--workers",
                    "1",
                    "--no-access-log",
                ],
                env,
            )
        if not wait_health("http://127.0.0.1:8080/api/health", 180):
            raise RuntimeError("Контур.DOC API did not become ready")
        processes["debug"] = start_process(
            "debug",
            [
                str(PYTHON),
                "-m",
                "uvicorn",
                "debug_web.main:app",
                "--host",
                "0.0.0.0",
                "--port",
                "8081",
                "--workers",
                "1",
                "--no-access-log",
            ],
            env,
        )
        if not wait_health("http://127.0.0.1:8081/healthz", 30):
            raise RuntimeError("Diagnostics API did not become ready")
        processes["mail"] = start_process(
            "mail",
            [str(PYTHON), "-m", "mail_gateway.main"],
            env,
        )
        STATUS_PATH.write_text(
            json.dumps(
                {
                    "profile": profile,
                    "llm_device": llm_device,
                    "supervisor_pid": os.getpid(),
                    "processes": {name: process.pid for name, process in processes.items()},
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        while not STOP_PATH.exists():
            failed = [process for process in processes.values() if process.poll() is not None]
            if failed:
                raise RuntimeError(f"A child process exited: {[item.returncode for item in failed]}")
            time.sleep(2)
    finally:
        terminate(list(processes.values()))


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
    STOP_PATH.unlink(missing_ok=True)
    profile = PROFILE_PATH.read_text(encoding="ascii").strip().lower()
    if profile not in {"gpu", "safe"}:
        raise RuntimeError(f"Unknown native profile: {profile}")
    log(f"Native supervisor started, profile={profile}")
    while not STOP_PATH.exists():
        try:
            run_stack(profile)
        except Exception as exc:
            log(f"Stack failed: {type(exc).__name__}: {exc}")
        if not STOP_PATH.exists():
            time.sleep(5)
    log("Native supervisor stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
