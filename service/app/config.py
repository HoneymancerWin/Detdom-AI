import os
from pathlib import Path

from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent.parent
load_dotenv(BASE / ".env")

DATA = BASE / "data"
UPLOADS = DATA / "uploads"
UPLOADS.mkdir(parents=True, exist_ok=True)


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"В .env не заполнен {name}")
    return value


BOT_TOKEN = _required("BOT_TOKEN")
ADMIN_IDS = {int(x) for x in os.environ.get("ADMIN_IDS", "").replace(" ", "").split(",") if x}
API_ID = int(_required("API_ID"))
API_HASH = _required("API_HASH")

LLM_API_KEY = _required("LLM_API_KEY")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://openrouter.ai/api/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "nousresearch/hermes-4-70b")
# Для моделей с «размышлением» (например Gemini 2.5): none — отвечать сразу, без долгих раздумий
LLM_REASONING_EFFORT = os.environ.get("LLM_REASONING_EFFORT", "").strip()
# Распознавание голосовых (OpenAI-совместимое API, тот же ключ), например whisper-1. По умолчанию выключено
STT_MODEL = os.environ.get("STT_MODEL", "").strip()
if STT_MODEL.lower() in ("off", "0", "none"):
    STT_MODEL = ""
STT_MAX_SECONDS = int(os.environ.get("STT_MAX_SECONDS", "180"))

WEBAPP_URL = _required("WEBAPP_URL").rstrip("/")
# Версия файлов приложения: меняется при каждом обновлении, чтобы Telegram не показывал старую копию из кеша
APP_VERSION = format(max(int(p.stat().st_mtime) for p in (BASE / "webapp").iterdir()), "x")
WEBAPP_OPEN_URL = f"{WEBAPP_URL}/?v={APP_VERSION}"
SECRET_KEY = _required("SECRET_KEY")

CRYPTOBOT_TOKEN = os.environ.get("CRYPTOBOT_TOKEN", "").strip()
CRYPTOBOT_TESTNET = os.environ.get("CRYPTOBOT_TESTNET", "0") == "1"
XROCKET_TOKEN = os.environ.get("XROCKET_TOKEN", "").strip()

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8080"))
