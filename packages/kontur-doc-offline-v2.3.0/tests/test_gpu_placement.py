from native_windows.supervisor import detect_qwen_gpu, environment


def test_detects_qwen_gpu_by_memory_growth() -> None:
    before = {0: 2314, 1: 2314}
    after = {0: 6200, 1: 2314}
    assert detect_qwen_gpu(before, after, "Vulkan1") == 0


def test_does_not_guess_qwen_gpu_without_memory_growth() -> None:
    before = {0: 2314, 1: 2314}
    after = {0: 2380, 1: 2340}
    assert detect_qwen_gpu(before, after, "Vulkan1") is None


def test_ocr_environment_pins_other_physical_gpu() -> None:
    env = environment("gpu", "Vulkan1", ocr_gpu_index=1, qwen_gpu_index=0)
    assert env["CUDA_VISIBLE_DEVICES"] == "1"
    assert env["PADDLE_DEVICE"] == "gpu:0"
    assert env["OCR_PHYSICAL_GPU_INDEX"] == "1"
    assert env["SUMMARY_LLM_PHYSICAL_GPU_INDEX"] == "0"


def test_safe_profile_reports_cpu_instead_of_assigned_gpu() -> None:
    env = environment("safe", "Vulkan0", ocr_gpu_index=0, qwen_gpu_index=0)
    assert env["PADDLE_DEVICE"] == "cpu"
    assert env["OCR_PHYSICAL_GPU_INDEX"] == "cpu"
