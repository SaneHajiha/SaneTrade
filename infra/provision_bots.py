"""Use a private Core terminal to pin a destination. This tool sends no messages."""

import argparse
import getpass
import json
import os
import secrets
from pathlib import Path

from pydantic import SecretStr

from infra.provision_preview_auth import write_private
from services.api.bot_delivery import HOSTS, Bot


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("provider", choices=tuple(HOSTS))
    parser.add_argument("--config", type=Path, required=True)
    args = parser.parse_args()
    if (
        args.config.exists()
        or args.config.is_symlink()
        or (os.name == "posix" and args.config.parent.stat().st_mode & 0o077)
    ):
        raise SystemExit("مسیر تازه در پوشهٔ خصوصی لازم است.")
    token = SecretStr(getpass.getpass("توکن ربات: "))
    code = secrets.token_hex(12)
    print("در گفت‌وگوی خصوصی با همین ربات این پیام را وارد کنید: /start " + code)
    if getpass.getpass("پس از ارسال پیام در خود ربات، اینجا فقط Enter بزنید: "):
        raise SystemExit("اینجا متنی وارد نشود. برای اتصال دوباره تلاش کنید.")
    try:
        chat = Bot(args.provider, token, None).discover(code)
    except (OSError, ValueError):
        raise SystemExit("اعتبار ربات یا مقصد خصوصی احراز نشد. هیچ فایلی نوشته نشد.") from None
    if getpass.getpass("مقصد خصوصی کشف شد. برای ثبت واژهٔ YES را وارد کنید: ") != "YES":
        raise SystemExit("ثبت مقصد لغو شد.")
    write_private(
        args.config,
        json.dumps(
            {
                "provider": args.provider,
                "token": token.get_secret_value(),
                "approved_chat": chat,
            }
        ),
    )
    print("پیکربندی خصوصی ثبت شد. پیام آزمایشی به مجوز جداگانه نیاز دارد.")


if __name__ == "__main__":
    main()
