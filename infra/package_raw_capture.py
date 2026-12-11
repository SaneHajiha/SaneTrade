"""Export an exact, source-only bridge release for the private Windows runtime."""

import argparse
import hashlib
import io
import re
import subprocess
import tarfile
from pathlib import Path
from shutil import which
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

BRIDGE = "services/mt5-bridge-ro/src/"
FILES = (
    "infra/install-raw-capture.ps1",
    "infra/run-raw-capture.ps1",
    "infra/launch_raw_capture.py",
    "infra/snapshot_raw_capture.py",
    "infra/verify_raw_capture.py",
    "services/mt5-bridge-ro/requirements-s1-win-amd64.txt",
    f"{BRIDGE}mt5_bridge_ro",
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("revision")
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}", args.revision):
        raise ValueError("Pass the full tested Git revision")
    root = Path(__file__).resolve().parents[1]
    git = which("git")
    if git is None:
        raise RuntimeError("Git is required to package an exact revision")
    source = subprocess.check_output(  # noqa: S603 — Git archive with a validated revision
        [git, "archive", args.revision, *FILES],
        cwd=root,
    )
    with (
        tarfile.open(fileobj=io.BytesIO(source)) as files,
        ZipFile(args.archive, "x", ZIP_DEFLATED) as archive,
    ):
        for member in files.getmembers():
            if not member.isfile():
                continue
            content = files.extractfile(member)
            if content is None:
                raise ValueError(f"Unable to read {member.name}")
            name = member.name.removeprefix(BRIDGE).removeprefix("infra/")
            if name.startswith("services/mt5-bridge-ro/"):
                name = Path(name).name
            header = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            archive.writestr(header, content.read(), compress_type=ZIP_DEFLATED)
    with args.archive.open("rb") as stream:
        print(hashlib.file_digest(stream, "sha256").hexdigest())


if __name__ == "__main__":
    main()
