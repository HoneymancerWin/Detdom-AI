import asyncio
import logging
import re

from openai import AsyncOpenAI

from .config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, LLM_REASONING_EFFORT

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
