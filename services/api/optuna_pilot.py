"""Isolate optional ADR-017 packages from the API and its credentials."""

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "optuna_workspace_section.py"


def runtime() -> Path | None:
    configured = os.environ.get("SANETRADE_RESEARCH_PYTHON")
    if not configured:
        return None
    path = Path(configured)
    if (
        not path.is_absolute()
        or not path.is_file()
        or path.name not in {"python", "python.exe"}
        or not SCRIPT.is_file()
    ):
        return None
    return path


def pilot_section(plan: dict[str, object]) -> bytes:
    python = runtime()
    if python is None:
        raise ValueError("Missing pilot runtime")
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "TEMP", "TMP") if k in os.environ}
    env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
    proc = subprocess.run(  # noqa: S603 - fixed script, admin-only interpreter, no shell
        [str(python), "-I", str(SCRIPT)],
        input=json.dumps(plan, allow_nan=False).encode(),
        timeout=8,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        cwd=ROOT,
    )
    return proc.stdout
