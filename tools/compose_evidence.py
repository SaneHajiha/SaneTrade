"""Verify the provisioned Compose database from the application process."""

import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from services.api.main import make_app
from services.api.settings import Settings

if __name__ == "__main__":
    root = Path("evidence/G0-E")
    root.mkdir(exist_ok=True, parents=True)
    service = subprocess.check_output(
        ["docker", "compose", "ps", "db", "--format", "json"], text=True
    )
    lines = [json.loads(line) for line in service.splitlines() if line.strip()]
    states = lines[0] if len(lines) == 1 and isinstance(lines[0], list) else lines
    if len(states) != 1 or states[0]["Health"] != "healthy":
        raise RuntimeError("The Compose DB is not healthy")
    with TestClient(make_app(Settings())) as client:
        response = client.get("/ready")
        response.raise_for_status()
        state = response.json()
        if state != {"status": "ready", "database": "reachable"}:
            raise RuntimeError("API did not verify access to Compose")
    log = root / "clean-compose.log"
    log.write_text(f"PostgreSQL Compose health: healthy\nAPI /ready: {state}\n", encoding="utf-8")
    (root / "manual-checks.json").write_text(
        json.dumps(
            [
                {
                    "id": "clean-compose",
                    "status": "PASS",
                    "reason": "Compose healthy; API reached PostgreSQL",
                    "log": log.name,
                }
            ]
        )
        + "\n",
        encoding="utf-8",
    )
