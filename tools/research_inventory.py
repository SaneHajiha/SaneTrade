"""Write an installed-runtime CycloneDX inventory and its package lock fingerprint."""

import hashlib
import json
from importlib.metadata import distributions
from pathlib import Path
from typing import Any


def inventory(lock: Path) -> dict[str, Any]:
    components = []
    for package in sorted(distributions(), key=lambda item: item.name.lower()):
        meta = package.metadata
        license_name = meta.get("License-Expression") or meta.get("License")
        if not license_name or "\n" in license_name or len(license_name) > 160:
            classifiers = meta.get_all("Classifier") or []
            license_name = next(
                (
                    name.rsplit(" :: ", 1)[-1]
                    for name in classifiers
                    if name.startswith("License :: ")
                ),
                "UNKNOWN",
            )
        components.append(
            {
                "type": "library",
                "name": package.name,
                "version": package.version,
                "purl": f"pkg:pypi/{package.name.lower().replace('_', '-')}@{package.version}",
                "licenses": [{"license": {"name": license_name.strip()}}],
            }
        )
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "properties": [
                {"name": "lock:sha256", "value": hashlib.sha256(lock.read_bytes()).hexdigest()}
            ]
        },
        "components": components,
    }


if __name__ == "__main__":
    print(json.dumps(inventory(Path("research-requirements.lock")), indent=2))
