"""Command line entry point:  uv run socmint <command>

  serve                    start the dashboard + API (default http://127.0.0.1:8000)
  demo [--no-llm]          build and analyse the synthetic demo investigation
  telegram-login           one-time interactive login of the dedicated collector account
  telegram-status          check that the saved Telegram session is authorised
  telegram-secure-session  encrypt the Telegram session at rest (removes the plain file)
"""
from __future__ import annotations

import argparse
import asyncio
import sys


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="socmint")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=None)
    d = sub.add_parser("demo")
    d.add_argument("--no-llm", action="store_true")
    sub.add_parser("telegram-login")
    sub.add_parser("telegram-status")
    sec = sub.add_parser("telegram-secure-session")
    sec.add_argument("--keep-plain", action="store_true", help="keep the unencrypted session file as well")
    args = ap.parse_args(argv)

    if args.cmd in (None, "serve"):
        import uvicorn

        from .config import settings
        host = getattr(args, "host", "127.0.0.1")
        port = getattr(args, "port", None) or settings.api_port
        print(f"Threadline dashboard: http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}")
        uvicorn.run("socmint.api:app", host=host, port=port, log_level="info")
    elif args.cmd == "demo":
        from . import investigations, pipeline
        from .db import connect, one
        inv = investigations.create_demo(use_llm=not args.no_llm)
        print(f"Building synthetic demo investigation #{inv} ...")
        pipeline._run(inv, True)
        r = one(connect(), "SELECT status, error FROM investigations WHERE id=?", (inv,))
        print(f"Done: {r['status']} {r['error'] or ''}")
    elif args.cmd == "telegram-login":
        from .collectors.tg_session import make_client
        from .config import settings

        async def login():
            client = make_client()
            await client.start(phone=settings.telegram_phone or None)
            me = await client.get_me()
            print(f"Logged in. Account id {me.id}. Session stored at {settings.telegram_session_path}")
            await client.disconnect()
        asyncio.run(login())
    elif args.cmd == "telegram-status":
        from .collectors.telegram import telegram_status
        print(asyncio.run(telegram_status()))
    elif args.cmd == "telegram-secure-session":
        from .collectors.tg_session import encrypt_existing_session
        p = encrypt_existing_session(delete_plain=not args.keep_plain)
        print(f"Encrypted session written to {p}" + ("" if args.keep_plain else "; plain session file removed."))
    else:
        ap.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
