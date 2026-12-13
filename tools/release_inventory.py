"""Generate a candidate inventory with exact locked dependencies and observed service metadata."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

LOCKS = (
    "uv.lock",
    "apps/web/package-lock.json",
    "research-requirements.lock",
    "research-numba.lock",
    "services/mt5-bridge-ro/requirements-s1-win-amd64.txt",
)


def record(
    revision: str, image: str, deployed_revision: str, terminal_build: str | None
) -> dict[str, object]:
    if not re.fullmatch(r"[a-f0-9]{40}", revision) or not re.fullmatch(
        r"[a-f0-9]{40}", deployed_revision
    ):
        raise ValueError("Commit IDs must be full hexadecimal SHA values")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise ValueError("Expected the runtime image content digest")
    if terminal_build is not None and not re.fullmatch(r"[0-9.]{1,24}", terminal_build):
        raise ValueError("Only a decimal build or version is accepted")
    hashes = {
        name: hashlib.sha256(
            subprocess.check_output(["git", "show", f"{revision}:{name}"])
        ).hexdigest()
        for name in LOCKS
    }
    return {
        "revision": revision,
        "lockfile_sha256": hashes,
        "observed_preview_image": image,
        "observed_preview_revision": deployed_revision,
        "candidate_is_installed": revision == deployed_revision,
        "observed_terminal_version": terminal_build,
        "terminal_version_reason": None if terminal_build else "No authorized live observation",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--deployed-revision", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--terminal-build")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = record(args.revision, args.image, args.deployed_revision, args.terminal_build)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
