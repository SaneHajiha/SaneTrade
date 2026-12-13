"""Use a private Core terminal to pin a destination. This tool sends no messages."""

import argparse
import getpass
import json
import os
import secrets
from pathlib import Path

from pydantic import SecretStr

from infra.provision_preview_auth import write_private
from services.api.bot_delivery import HOSTS, Bot, ProviderRejected, RetryLater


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
    token = SecretStr(getpass.getpass("Bot token (hidden): ").strip())
    code = secrets.token_hex(12)
    print("Send this exact line to your bot in a private chat: /start " + code)
    bot = Bot(args.provider, token, None)
    for _ in range(3):
        if getpass.getpass("After sending it in the app, press Enter here: "):
            raise SystemExit("Only press Enter at this prompt.")
        try:
            chat = bot.discover(code)
            break
        except ProviderRejected as error:
            raise SystemExit(f"Bot API returned HTTP {error.status}. Setup stopped.") from None
        except RetryLater as error:
            raise SystemExit(f"Bot API is rate-limited. Retry after {error.seconds}s.") from None
        except ValueError:
            raise SystemExit("The token format is invalid.") from None
        except OSError as error:
            print(str(error))
    else:
        raise SystemExit("Private chat confirmation did not complete.")
    if getpass.getpass("Private destination confirmed. Type YES to save it: ") != "YES":
        raise SystemExit("Destination was not saved.")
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
