"""Build gate evidence without inferring results from missing logs."""

import argparse
import hashlib
import json
import platform
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from tools.spec import ROOT, tasks

SCOPES = {
    "A05-lake": ("tests-python", "Parquet range, multiplicity and tamper checks"),
    "A11-queue": ("postgres", "Database outbox only; no order execution"),
    "A13-panel": ("A13-panel", "RTL scaffold and six UI states"),
    "A14-secret": ("A14-secret", "Source secret scan; config redaction in tests-python"),
    "A16-parameters": ("tests-python", "Immutable versions and registry validation"),
    "A22-time": ("tests-python", "Synthetic DST and clock skew"),
    "A29-A49": ("A29-A49", "License gate and CycloneDX lock inventory"),
    "A47-A48": ("A47-A48", "Registry consistency and requirement trace"),
    "A54-mock": ("tests-python", "Read-only mock fault behavior"),
    "A56-bridge": ("A56", "Static bridge and exporter path checks"),
}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def generate(root: Path, gate: str) -> dict:
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    results = json.loads((root / "ci-results.json").read_text(encoding="utf-8"))
    if results["commit"] != commit:
        raise ValueError("CI results do not match HEAD")
    records = results["checks"]
    for row in records:
        log = root / row["log"]
        if not log.is_file():
            raise ValueError(f"Missing log {log}")
        row["sha256"] = sha(log)
    by_id = {row["id"]: row for row in records}
    for target, (source, scope) in SCOPES.items():
        if target != source:
            original = by_id[source]
            records.append({**original, "id": target, "scope": scope})
        else:
            by_id[source]["scope"] = scope
    manual_path = root / "manual-checks.json"
    if manual_path.exists():
        for row in json.loads(manual_path.read_text(encoding="utf-8")):
            if row["status"] not in {"PASS", "FAIL", "BLOCKED"}:
                raise ValueError("Invalid manual check status")
            if row["status"] == "PASS":
                log = root / row["log"]
                if not log.is_file():
                    raise ValueError(f"Missing manual check log {log}")
                row["sha256"] = sha(log)
            records.append(row)
    for identifier, reason in {
        "clean-compose": "Clean machine Docker Compose run requires available Docker",
        "owner-review": "Threat model review and gate approval need the owner",
        "hosted-ci": "No remote configured for protected PR and merge check",
    }.items():
        if not any(row["id"] == identifier for row in records):
            records.append({"id": identifier, "status": "BLOCKED", "log": None, "reason": reason})
    status = (
        "FAIL"
        if any(row["status"] == "FAIL" for row in records)
        else "BLOCKED"
        if any(row["status"] == "BLOCKED" for row in records)
        else "PASS"
    )
    sources = [ROOT / file for file in ("uv.lock", "apps/web/package-lock.json")]
    data = {
        "gate": gate,
        "status": status,
        "commit": commit,
        "task_ids": sorted(k for k, task in tasks().items() if task["gate"] == gate),
        "created_at": datetime.now(UTC).isoformat(),
        "checks": records,
        "data_hashes": {
            path.relative_to(ROOT).as_posix(): sha(path)
            for path in sorted((ROOT / "tests").rglob("test_*.py"))
        },
        "env": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "lock_hash": sha(sources[0]),
            "npm_lock_hash": sha(sources[1]),
        },
    }
    (root / "manifest.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    lines = [
        f"# {gate} — {status}",
        "",
        f"Commit \`{commit}\`",
        "",
        "| Check | Result | Evidence |",
        "|---|---|---|",
    ]
    for row in records:
        log = f"[log]({row['log']})" if row["log"] else ""
        lines.append(f"| {row['id']} | {row['status']} | {row['reason']} {log} |")
    (root / "manifest.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--gate", choices=["G0-E"], default="G0-E")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    print(generate(args.output or ROOT / "evidence" / args.gate, args.gate)["status"])
