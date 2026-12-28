import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from services.api.main import make_app
from services.api.project_progress import read_registry
from services.api.settings import Settings


def test_registry_requires_complete_namespaces_and_authentication(tmp_path: Path):
    task = {
        "title": "Synthetic fixture",
        "state": "READY_NOW",
        "evidence_level": "TESTED_SYNTHETIC",
        "acceptance": "Synthetic",
        "next_action": "Review",
        "depends_on": [],
    }
    fixture = {
        "schema_version": 1,
        "revision": "b" * 40,
        "as_of_utc": "2026-03-16T08:00:00Z",
        "tasks": [dict(task, id=f"CX-{i:03}") for i in range(1, 124)],
        "criteria": [
            {"id": f"A{i:02}", "title": "Synthetic", "evidence_level": "PENDING", "evidence": ""}
            for i in range(1, 60)
        ],
        "sms_tasks": [dict(task, id="SMS-001")],
        "measures": [{"title": "Accepted", "confirmed": 0, "total": 123, "basis": "Synthetic"}],
        "decisions": [],
    }
    file = tmp_path / "synthetic-project.json"
    file.write_text(json.dumps(fixture), encoding="utf-8")
    read = read_registry(file)
    assert (len(read.tasks), len(read.criteria), len(read.sms_tasks)) == (123, 59, 1)
    with TestClient(make_app(Settings(project_progress_file=file))) as client:
        assert client.get("/v1/project/progress").status_code == 403
    fixture["tasks"][0]["id"] = "SMS-001"
    file.write_text(json.dumps(fixture), encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid project registry IDs"):
        read_registry(file)
