from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def vulkan_devices() -> list[str]:
    executable = ROOT / "llama-vulkan" / "llama-server.exe"
    if not executable.is_file():
        return []
    try:
        result = subprocess.run(
            [str(executable), "--list-devices"],
            cwd=executable.parent,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return []
    return [
        line.strip()
        for line in (result.stdout + "\n" + result.stderr).splitlines()
        if line.strip().startswith("Vulkan") and ":" in line
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=("gpu", "safe"), required=True)
    args = parser.parse_args()

    import torch

    vulkan = vulkan_devices()
    report: dict[str, object] = {
        "profile": args.profile,
        "windows": platform.platform(),
        "python": sys.version.split()[0],
        "torch": torch.__version__,
        "torch_cuda_runtime": torch.version.cuda,
        "vulkan_devices": vulkan,
    }

    if args.profile == "gpu":
        report["cuda_available"] = torch.cuda.is_available()
        report["cuda_device_count"] = torch.cuda.device_count()
        if not torch.cuda.is_available() or torch.cuda.device_count() < 2:
            print(json.dumps(report, ensure_ascii=False, indent=2))
            print(
                "GPU profile is unavailable. Use NATIVE-INSTALL-SAFE.cmd.",
                file=sys.stderr,
            )
            return 2
        cuda_devices = [
            {
                "index": index,
                "name": torch.cuda.get_device_name(index),
                "memory_mb": torch.cuda.get_device_properties(index).total_memory
                // 2**20,
            }
            for index in range(torch.cuda.device_count())
        ]
        report["cuda_devices"] = cuda_devices
        invalid = [
            device
            for device in cuda_devices[:2]
            if "T4" not in str(device["name"]).upper()
            or int(device["memory_mb"]) < 15000
        ]
        if invalid:
            print(json.dumps(report, ensure_ascii=False, indent=2))
            print(
                "GPU profile requires two Tesla T4 vGPUs with at least 15000 MiB each.",
                file=sys.stderr,
            )
            return 4
        if len(vulkan) < 2:
            print(json.dumps(report, ensure_ascii=False, indent=2))
            print(
                "GPU profile requires both T4 vGPUs to be visible to Vulkan.",
                file=sys.stderr,
            )
            return 5
        kernel_results = []
        with torch.inference_mode():
            for index in range(2):
                device = f"cuda:{index}"
                left = torch.arange(4096, device=device, dtype=torch.float16)
                kernel_results.append(float((left * left).sum().cpu()))
        report["cuda_kernel_results"] = kernel_results
    else:
        os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
        with torch.inference_mode():
            value = float((torch.arange(4096, dtype=torch.float32) ** 2).sum())
        report["cpu_kernel_result"] = value

    required = [
        ROOT / "models" / "PaddleOCR-VL-1.6" / "model.safetensors",
        ROOT / "models" / "PP-DocLayoutV3_safetensors" / "model.safetensors",
        ROOT
        / "models"
        / "Qwen3.5-4B-GGUF"
        / "Qwen_Qwen3.5-4B-Q5_K_M.gguf",
    ]
    missing = [str(path) for path in required if not path.is_file()]
    report["missing_models"] = missing
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 3 if missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
