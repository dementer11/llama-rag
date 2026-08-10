from __future__ import annotations

import sys
from pathlib import Path

import uvicorn


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

uvicorn.run(
    "debug_web.main:app",
    host="0.0.0.0",
    port=8081,
    workers=1,
    access_log=False,
)
