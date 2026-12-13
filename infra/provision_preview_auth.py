"""Provision one owner. Secrets are written only to private files."""

import argparse
import base64
import getpass
import json
import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote

from services.api.auth import password_verifier, recovery_hash


def write_private(path: Path, content: str) -> None:
    write_private_bytes(path, content.encode())


def write_private_bytes(path: Path, content: bytes) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(content)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--login", required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--enrollment", type=Path, required=True)
    parser.add_argument("--recovery", type=Path, required=True)
    parser.add_argument("--qr", type=Path)
    parser.add_argument("--production-password-file", type=Path)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[a-z0-9._-]{1,48}", args.login):
        raise ValueError("Invalid Preview owner login")
    paths = [args.config, args.enrollment, args.recovery]
    if args.qr:
        paths.append(args.qr)
    if args.production_password_file:
        paths.append(args.production_password_file)
    if len({path.resolve() for path in paths}) != len(paths) or any(
        path.exists() or path.is_symlink() for path in paths
    ):
        raise FileExistsError("Choose distinct fresh private paths")
    for path in paths:
        if os.name == "posix" and path.parent.stat().st_mode & 0o077:
            raise ValueError("Both files must be in a private directory")
    qrencode = shutil.which("qrencode") if args.qr is not None else None
    if args.qr and not qrencode:
        raise RuntimeError("The optional native qrencode tool is unavailable")
    if args.production_password_file:
        value = secrets.token_urlsafe(24)
        issuer = "SaneTrade Production"
    else:
        value = getpass.getpass("Preview password: ")
        if not value or len(value) > 128:
            raise SystemExit("Enter a nonempty Preview password (up to 128 characters).")
        issuer = "SaneTrade Preview"
    salt = secrets.token_bytes(16)
    seed = base64.b32encode(secrets.token_bytes(20)).decode()
    recovery = tuple(secrets.token_hex(16) for _ in range(8))
    enrollment = (
        f"otpauth://totp/{quote(issuer + ':' + args.login)}"
        f"?secret={seed}&issuer={quote(issuer)}&digits=6&period=30"
    )
    if qrencode and args.qr:
        qr = subprocess.run(  # noqa: S603 - fixed executable, private input on stdin
            [qrencode, "-t", "PNG", "-o", "-"],
            input=enrollment.encode(),
            capture_output=True,
            check=False,
            timeout=15,
        )
        if qr.returncode or not qr.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("Enrollment QR generation failed")
        write_private_bytes(args.qr, qr.stdout)
    config = {
        "fixture_key": secrets.token_hex(32),
        "identities": [
            {
                "login": args.login,
                "role": "owner",
                "salt": salt.hex(),
                "verifier": password_verifier(value, salt),
                "totp": seed,
                "recovery_hashes": [recovery_hash(code, salt) for code in recovery],
            }
        ],
    }
    write_private(args.enrollment, enrollment)
    write_private(args.recovery, "\n".join(recovery) + "\n")
    if args.production_password_file:
        config["profile"] = "production_generated"
        write_private(args.production_password_file, value + "\n")
    write_private(args.config, json.dumps(config))
    print("Private configuration and enrollment files were created.")


if __name__ == "__main__":
    main()
