"""Provision one Preview owner interactively. Secrets are written only to private files."""

import argparse
import base64
import getpass
import json
import os
import re
import secrets
from pathlib import Path
from urllib.parse import quote

from services.api.auth import password_verifier


def write_private(path: Path, content: str) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(content)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--login", required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--enrollment", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9._-]{1,48}", args.login):
        raise ValueError("Invalid Preview owner login")
    if args.config.exists() or args.enrollment.exists():
        raise FileExistsError("Choose fresh private paths for both files")
    for path in (args.config, args.enrollment):
        if os.name == "posix" and path.parent.stat().st_mode & 0o077:
            raise ValueError("Both files must be in a private directory")
    value = getpass.getpass("Preview password: ")
    if not 14 <= len(value) <= 128 or value != getpass.getpass("Repeat Preview password: "):
        raise ValueError("Passwords must match and have at least 14 characters")
    salt = secrets.token_bytes(16)
    seed = base64.b32encode(secrets.token_bytes(20)).decode()
    config = {
        "identities": [
            {
                "login": args.login,
                "role": "owner",
                "salt": salt.hex(),
                "verifier": password_verifier(value, salt),
                "totp": seed,
            }
        ]
    }
    write_private(args.config, json.dumps(config))
    write_private(
        args.enrollment,
        f"otpauth://totp/{quote('SaneTrade Preview:' + args.login)}"
        f"?secret={seed}&issuer={quote('SaneTrade Preview')}&digits=6&period=30",
    )
    print("Private configuration and enrollment files were created.")


if __name__ == "__main__":
    main()
