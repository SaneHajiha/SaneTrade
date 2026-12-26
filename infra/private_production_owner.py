"""Bind Production TOTP in an interactive SSH terminal with no network access."""

import base64
import getpass
import hmac
import json
import sys
import time
from pathlib import Path

from infra.provision_preview_auth import main as provision
from infra.provision_preview_auth import write_private
from services.api.auth import totp_value


def main() -> None:
    # Segno is supplied as a checksummed, read-only wheel by the launch script.
    from segno import make_qr  # type: ignore[import-not-found]

    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise SystemExit("Use a private interactive SSH terminal.")
    pending = Path("/pending")
    prior = json.loads(Path("/prior.json").read_bytes())
    identities = prior["identities"]
    if len(identities) != 1 or identities[0]["role"] != "owner":
        raise SystemExit("Existing login identities require an individual migration plan.")
    login = identities[0]["login"]
    config = pending / "owner.json"
    if not config.exists():
        provision(
            [
                "--login",
                login,
                "--config",
                str(config),
                "--enrollment",
                str(pending / "totp.uri"),
                "--recovery",
                str(pending / "recovery"),
                "--production-password-file",
                str(pending / "password"),
            ]
        )
    print("Scan this QR with your Authenticator. Keep the SaneTrade Production entry.")
    make_qr((pending / "totp.uri").read_text().strip()).terminal(compact=True)
    owner = json.loads(config.read_bytes())
    seed = base64.b32decode(owner["identities"][0]["totp"])
    code = getpass.getpass("Current 6-digit Production code (hidden): ").strip()
    step = int(time.time()) // 30
    if not (code.isascii() and len(code) == 6 and code.isdecimal()) or not any(
        hmac.compare_digest(code, totp_value(seed, counter))
        for counter in range(step - 1, step + 2)
    ):
        raise SystemExit("TOTP did not match. Run enrollment again and enter the current code.")
    print("\033[3J\033[H\033[2J", end="")
    print(f"Production login: {login}")
    print("Production password:", (pending / "password").read_text().strip())
    print("Save these eight single-use recovery codes privately:")
    print((pending / "recovery").read_text().strip())
    if input("Type SAVED after storing the password and codes: ").strip() != "SAVED":
        raise SystemExit("Enrollment left pending. Run the same command to resume.")
    # Preserve validation of previously signed research artifacts.
    owner["fixture_key"] = prior.get("fixture_key")
    write_private(pending / "verified.json", json.dumps(owner))
    print("\033[3J\033[H\033[2J", end="")


if __name__ == "__main__":
    main()
