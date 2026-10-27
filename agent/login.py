"""Вход в рабочий аккаунт и создание файла сессии: python login.py acc1"""
import asyncio
import sys
from pathlib import Path

import yaml
from telethon import TelegramClient

BASE = Path(__file__).parent
CFG = yaml.safe_load((BASE / "config.yaml").read_text(encoding="utf-8"))


async def main(name: str) -> None:
    acc = next((a for a in CFG["accounts"] if a["session"] == name), {})
    (BASE / "sessions").mkdir(exist_ok=True)
    client = TelegramClient(str(BASE / "sessions" / name), CFG["api_id"], CFG["api_hash"],
                            proxy=acc.get("proxy"))
    await client.start()  # спросит номер, код из Telegram и пароль 2FA, если он есть
    me = await client.get_me()
    print(f"Готово: {name} -> {me.first_name} (@{me.username}), id {me.id}")
    await client.disconnect()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Использование: python login.py <session>, например: python login.py acc1")
    asyncio.run(main(sys.argv[1]))
