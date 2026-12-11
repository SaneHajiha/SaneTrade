"""Prove SOPS exec-env can load a synthetic DSN without exposing it in logs."""

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

FIXTURE = b"SANETRADE_DATABASE_URL=postgresql://dev:placeholder@127.0.0.1/dev\n"


def probe(sops: str, keygen: str, scratch: Path) -> None:
    scratch.mkdir(parents=True, exist_ok=True)
    key = subprocess.run([keygen], capture_output=True, check=True).stdout
    recipient = (
        subprocess.run([keygen, "-y"], input=key, capture_output=True, check=True)
        .stdout.decode("ascii")
        .strip()
    )
    identity = next(
        row for row in key.decode("ascii").splitlines() if row.startswith("AGE-SECRET-KEY-")
    )
    environment = {
        **os.environ,
        "SOPS_AGE_KEY": identity,
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""),
    }
    with tempfile.TemporaryDirectory(dir=scratch) as name:
        directory = Path(name)
        fixture = directory / "fixture.env"
        fixture.write_bytes(FIXTURE)
        encrypted = subprocess.run(
            [
                sops,
                "encrypt",
                "--input-type",
                "dotenv",
                "--output-type",
                "dotenv",
                "--age",
                recipient,
                str(fixture),
            ],
            env=environment,
            capture_output=True,
            check=True,
        ).stdout
        if b"placeholder@" in encrypted:
            raise RuntimeError("The synthetic value is present in cleartext")
        fixture.write_bytes(encrypted)
        command = "python -m tools.sops_probe --child"
        result = subprocess.run(
            [sops, "--input-type", "dotenv", "exec-env", str(fixture), command],
            env=environment,
            capture_output=True,
            check=True,
        )
        if result.stdout.strip() != b"SOPS environment and redaction verified":
            raise RuntimeError("Unexpected SOPS child output")
        print(result.stdout.decode().strip())


def child() -> None:
    from services.api.settings import Settings

    config = Settings()
    expected = FIXTURE.decode().strip().split("=", 1)[1]
    forbidden = expected.split("://", 1)[1]
    if config.connection_url() != expected or forbidden in repr(config) + config.model_dump_json():
        raise RuntimeError("SOPS environment or redaction failed")
    print("SOPS environment and redaction verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sops", default="sops")
    parser.add_argument("--age-keygen", default="age-keygen")
    parser.add_argument("--scratch", type=Path, default=Path("work"))
    parser.add_argument("--child", action="store_true")
    args = parser.parse_args()
    if args.child:
        child()
    else:
        probe(args.sops, args.age_keygen, args.scratch)
