"""Send one owner-confirmed private test using the durable delivery lifecycle."""

import argparse
import json
import os
from contextlib import closing
from pathlib import Path
from uuid import UUID

from pydantic import SecretStr

from services.api.bot_delivery import HOSTS, Bot, dispatch_one, enqueue, open_queue


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--queue", type=Path, required=True)
    parser.add_argument("--event", type=UUID, required=True)
    args = parser.parse_args()
    if (
        args.config.is_symlink()
        or args.queue.is_symlink()
        or os.name == "posix"
        and (args.config.stat().st_mode & 0o077 or args.queue.parent.stat().st_mode & 0o077)
    ):
        raise SystemExit("فایل و پوشهٔ خصوصی لازم است.")
    if os.name == "posix":
        os.umask(0o077)
    try:
        body = json.loads(args.config.read_text(encoding="utf-8"))
        provider, chat = body["provider"], body["approved_chat"]
        if provider not in HOSTS or type(chat) is not int:
            raise ValueError
        bot = Bot(provider, SecretStr(body["token"]), chat)
    except (OSError, ValueError, KeyError, TypeError):
        raise SystemExit("پیکربندی خصوصی معتبر نیست.") from None
    if input("برای ارسال یک پیام آزمایشی به مقصد تأییدشده، SEND را بنویسید: ") != "SEND":
        raise SystemExit("ارسال لغو شد.")
    with closing(open_queue(args.queue)) as conn:
        enqueue(conn, bot, args.event, "TEST")
        status = dispatch_one(conn, bot)
    print("نتیجهٔ صف خصوصی: " + status)


if __name__ == "__main__":
    main()
