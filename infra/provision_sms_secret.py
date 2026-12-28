"""Install a private provider file without echoing the API key."""

import argparse
import json
import os
from getpass import getpass
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import SecretStr, ValidationError

from services.api.sms_admin import SmsSecret


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    path: Path = args.destination
    if not path.is_absolute() or path.is_symlink() or path.exists():
        raise SystemExit("Use a new absolute destination inside the private secret directory.")
    if not path.parent.is_dir() or path.parent.is_symlink() or path.parent.stat().st_mode & 0o027:
        raise SystemExit("The parent must be an existing private directory.")
    try:
        secret = SmsSecret(
            username=input("MeliPayamak panel username: ").strip(),
            api_key=SecretStr(getpass("MeliPayamak API key (hidden): ").strip()),
            sender=input("Sender line (optional): ").strip() or None,
            otp_body_id=int(raw) if (raw := input("OTP BodyId (optional): ").strip()) else None,
        )
    except (ValueError, ValidationError, EOFError):
        raise SystemExit("Invalid settings. No secret file was created.") from None
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            data = secret.model_dump(exclude={"api_key"})
            data["api_key"] = secret.api_key.get_secret_value()
            json.dump(data, stream)
            stream.flush()
            os.fsync(stream.fileno())
            os.link(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    print("SMS_SECRET_PROVISIONED. Provider checks and sending require separate activation.")


if __name__ == "__main__":
    main()
