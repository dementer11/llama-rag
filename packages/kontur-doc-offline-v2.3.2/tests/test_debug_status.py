from ocr_app.debug_status import _monitor_rows, _named_monitor_rows, _number


def test_monitor_rows_parses_nvidia_dmon_values() -> None:
    output = """
# gpu   pwr  gtemp  mtemp   sm   mem   enc   dec  jpg  ofa
    0    54     47      -   61    18     0     0    0    0
    1    39     45      -    4     2     0     0    0    0
"""
    rows = _monitor_rows(
        output,
        ["index", "power", "temperature", "memory_temperature", "sm", "memory", "encoder", "decoder", "jpeg", "ofa"],
    )
    assert rows[0]["sm"] == 61
    assert rows[1]["index"] == 1
    assert rows[0]["memory_temperature"] is None


def test_unavailable_nvidia_metrics_are_null() -> None:
    for value in ("-", "N/A", "[N/A]", "Not Supported"):
        assert _number(value) is None


def test_named_monitor_rows_accepts_grid_461_pmon_layout() -> None:
    output = """
# gpu        pid  type    sm   mem   enc   dec   fb   command
# Idx          #   C/G     %     %     %     %   MB   name
    0       1988     C    67    18     0     0 5759   python.exe
"""
    names = {
        "gpu": "gpu_index", "pid": "pid", "type": "type",
        "sm": "sm_util_pct", "mem": "memory_controller_util_pct",
        "enc": "encoder_util_pct", "dec": "decoder_util_pct",
        "fb": "used_memory_mb", "command": "process_name",
    }
    rows = _named_monitor_rows(output, names, [])
    assert rows == [{
        "gpu_index": 0,
        "pid": 1988,
        "type": "C",
        "sm_util_pct": 67,
        "memory_controller_util_pct": 18,
        "encoder_util_pct": 0,
        "decoder_util_pct": 0,
        "used_memory_mb": 5759,
        "process_name": "python.exe",
    }]
