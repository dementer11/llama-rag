from pathlib import Path


WEB = Path(__file__).parents[1] / "src" / "web"


def test_web_hides_internal_runtime_labels() -> None:
    visible_copy = (WEB / "index.html").read_text(encoding="utf-8") + (WEB / "app.js").read_text(encoding="utf-8")
    for internal_label in ("PADDLEOCR-VL", "QWEN ·", "T4 vGPU", "локальный сервис", ">LIVE<"):
        assert internal_label not in visible_copy


def test_web_status_uses_actual_device() -> None:
    script = (WEB / "app.js").read_text(encoding="utf-8")
    assert "deviceLabel(health.device, health.physical_gpu_index)" in script
    assert 'normalized.includes("cpu")' in script


def test_web_uses_kontur_doc_brand_and_russian_overview_copy() -> None:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    script = (WEB / "app.js").read_text(encoding="utf-8")
    assert "Контур.DOC" in html
    assert "Подготовить обзор" in html
    assert "саммари" not in (html + script).casefold()


def test_diagnostic_chart_has_stable_css_and_pixel_size() -> None:
    css = (WEB / "debug.css").read_text(encoding="utf-8")
    script = (WEB / "debug.js").read_text(encoding="utf-8")
    assert ".chart-card canvas" in css
    assert "height:190px" in css
    assert "getBoundingClientRect()" in script
    assert "ctx.setTransform(ratio,0,0,ratio,0,0)" in script


def test_diagnostics_expose_gpu_engines_and_history() -> None:
    html = (WEB / "debug.html").read_text(encoding="utf-8")
    script = (WEB / "debug.js").read_text(encoding="utf-8")
    for label in ("CUDA / SM", "NVENC", "NVDEC", "Контроллер памяти", "Температура", "PCIe"):
        assert label in script
    assert 'id="gpu-telemetry"' in html
    assert "series.length>180" in script


def test_native_stack_includes_diagnostics_service() -> None:
    root = WEB.parents[1]
    supervisor = (root / "src" / "native_windows" / "supervisor.py").read_text(encoding="utf-8")
    builder = (root / "scripts" / "build-release.ps1").read_text(encoding="utf-8")
    assert 'processes["debug"]' in supervisor
    assert '"debug_web"' in builder
    assert '"0.0.0.0"' in supervisor and '"8081"' in supervisor
