import asyncio
import logging
import re
import time

from openai import AsyncOpenAI

from .config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_REASONING_EFFORT, STT_MODEL

log = logging.getLogger("llm")
client = AsyncOpenAI(base_url=LLM_BASE_URL, api_key=LLM_API_KEY)
THINK_RE = re.compile(r"<think>.*?</think>", re.S)


async def generate(system: str, history: list[dict], temperature: float = 0.8, max_tokens: int = 600) -> str | None:
    for attempt in range(3):
        try:
            r = await client.chat.completions.create(
                model=LLM_MODEL, temperature=temperature, max_tokens=max_tokens,
                messages=[{"role": "system", "content": system}, *history],
                **({"reasoning_effort": LLM_REASONING_EFFORT} if LLM_REASONING_EFFORT else {}),
            )
            return THINK_RE.sub("", r.choices[0].message.content or "").strip()
        except Exception as e:
            log.warning("Ошибка нейросети (попытка %d): %s", attempt + 1, e)
            await asyncio.sleep(3 * 2 ** attempt)
    return None


_stt_paused_until = 0.0


async def transcribe(data: bytes, filename: str) -> str | None:
    """Голосовое → текст. None, если распознавание выключено или не удалось.
    После ошибки делаем паузу 15 минут, чтобы не слать платные запросы впустую."""
    global _stt_paused_until
    if not STT_MODEL or not data or time.time() < _stt_paused_until:
        return None
    try:
        r = await client.audio.transcriptions.create(model=STT_MODEL, file=(filename, data), language="ru")
        return (r.text or "").strip() or None
    except Exception as e:
        body = getattr(getattr(e, "response", None), "text", "") or ""
        log.warning("Не удалось распознать голосовое (модель %s): %s %s — пауза 15 минут", STT_MODEL, e, body[:300])
        _stt_paused_until = time.time() + 900
        return None
