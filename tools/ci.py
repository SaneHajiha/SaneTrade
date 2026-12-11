"""Run gate checks with separate logs and exit status."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from tools.spec import ROOT

PY = sys.executable
NPM = shutil.which("npm.cmd" if os.name == "nt" else "npm") or "npm"


def checks(root):
    web = [NPM, "--prefix", "apps/web"]
    modules = [PY, "-m"]
    return [
        ("lint", modules + ["ruff", "check"], ()),
        ("format", modules + ["ruff", "format", "--check"], ()),
        ("types-python", modules + ["mypy"], ()),
        ("tests-python", modules + ["pytest", "-q", "-m", "not postgres"], ()),
        ("A47-A48", modules + ["tools.spec", "lint"], ()),
        ("A56", modules + ["tools.security", "trade"], ()),
        ("A14-secret", modules + ["tools.security", "secrets"], ()),
        (
            "A29-A49",
            modules + ["tools.security", "sbom", "--output", str(root / "sbom.cdx.json")],
            (),
        ),
        ("audit-python", modules + ["pip_audit", "--local", "--strict"], ()),
        ("audit-web", web + ["audit", "--audit-level=high"], ()),
        ("OpenAPI-json", modules + ["tools.openapi"], ()),
        ("OpenAPI-client", web + ["run", "generate"], ()),
        (
            "OpenAPI-drift",
            [
                "git",
                "diff",
                "--exit-code",
                "--",
                "apps/web/openapi.json",
                "apps/web/src/api-schema.d.ts",
            ],
            (),
        ),
        ("build-web", web + ["run", "build"], ()),
        ("A13-panel", web + ["test"], ()),
        (
            "postgres",
            modules + ["pytest", "-q", "-m", "postgres"],
            ("SANETRADE_TEST_DATABASE_URL",),
        ),
    ]


def run(root):
    root.mkdir(exist_ok=True, parents=True)
    records = []
    for identifier, argv, required in checks(root):
        path = root / f"{identifier}.log"
        absent = [key for key in required if not os.environ.get(key)]
        if absent:
            reason = "Required environment missing: " + ", ".join(absent)
            status = "BLOCKED"
            path.write_text(reason + "\n", encoding="utf-8")
        else:
            with path.open("wb") as stream:
                try:
                    code = subprocess.run(
                        argv,
                        cwd=ROOT,
                        stdout=stream,
                        stderr=subprocess.STDOUT,
                        timeout=360,
                        check=False,
                    ).returncode
                except (OSError, subprocess.TimeoutExpired) as exc:
                    stream.write(f"{type(exc).__name__}\n".encode())
                    code = 1
            status, reason = ("PASS", "Exit 0") if code == 0 else ("FAIL", f"Exit {code}")
        records.append(dict(id=identifier, status=status, log=path.name, reason=reason))
        print(f"{identifier} {status}", flush=True)
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    snapshot = {"commit": rev, "checks": records}
    (root / "ci-results.json").write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    return not any(check["status"] != "PASS" for check in records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--gate", choices=["G0-E"], default="G0-E")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    raise SystemExit(0 if run(args.output or ROOT / "evidence" / args.gate) else 1)
