"""ИИ-функции через OpenRouter: разбор свободного текста, разбор тренировки, ответы на вопросы."""
from __future__ import annotations

import json
import logging
import os
import re

import aiohttp

API_URL = "https://openrouter.ai/api/v1/chat/completions"
API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()
# Можно указать несколько моделей через запятую: если первая перегружена, OpenRouter возьмёт следующую.
DEFAULT_MODELS = "nvidia/nemotron-3.5-super-vl:free,google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free"
MODELS = [m.strip() for m in os.getenv("OPENROUTER_MODEL", DEFAULT_MODELS).split(",") if m.strip()]
TIMEOUT = aiohttp.ClientTimeout(total=45)

log = logging.getLogger(__name__)


class AIError(Exception):
    """Понятное пользователю сообщение о сбое ИИ."""


def enabled() -> bool:
    return bool(API_KEY)


async def _chat(messages: list[dict], max_tokens: int = 700, temperature: float = 0.4) -> str:
    if not API_KEY:
        raise AIError("ИИ не подключён: добавьте OPENROUTER_API_KEY в файл .env.")
    payload = {
        "model": MODELS[0],
        "reasoning": {"enabled": False},  # без «размышлений»: быстрее и не съедает лимит токенов
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if len(MODELS) > 1:
        payload["models"] = MODELS[:3]  # OpenRouter принимает не больше 3 запасных моделей
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
        "X-Title": "Workout Tracker Bot",
    }
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT, trust_env=True) as session:
            async with session.post(API_URL, json=payload, headers=headers) as resp:
                data = await resp.json(content_type=None)
                if resp.status != 200:
                    msg = (data or {}).get("error", {}).get("message", "") if isinstance(data, dict) else ""
                    log.warning("OpenRouter %s: %s", resp.status, msg)
                    if resp.status == 401:
                        raise AIError("OpenRouter не принял ключ — проверьте OPENROUTER_API_KEY.")
                    if resp.status == 402:
                        raise AIError("На балансе OpenRouter закончились средства.")
                    if resp.status == 429:
                        raise AIError("Слишком много запросов к ИИ — попробуйте через минуту.")
                    raise AIError("ИИ сейчас недоступен, попробуйте позже.")
    except aiohttp.ClientError as e:
        log.warning("OpenRouter network error: %s", e)
        raise AIError("Не удалось связаться с ИИ — проверьте интернет и попробуйте позже.") from e
    except TimeoutError as e:
        raise AIError("ИИ отвечает слишком долго, попробуйте ещё раз.") from e
    try:
        content = data["choices"][0]["message"]["content"]
        if not content:
            raise TypeError("empty")
        return content.strip()
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise AIError("ИИ вернул пустой ответ, попробуйте ещё раз.") from e


# ---------- 1. Свободный ввод ----------

PARSE_PROMPT = """Ты разбираешь сообщения из дневника силовых тренировок.
Пользователь пишет в свободной форме, что он сделал. Извлеки все подходы.
Верни ТОЛЬКО JSON без пояснений в формате:
{"sets": [{"exercise": "Жим лежа", "weight": 80, "reps": 10}]}

Правила:
- Каждый подход — отдельный элемент. «3 по 10 на 80» = три одинаковых подхода.
- weight — вес в кг числом; упражнения со своим весом (подтягивания, отжимания, брусья) — 0.
  Фунты (lb) переведи в кг и округли до 0.5.
- reps — целое число повторений.
- exercise — короткое название по-русски с заглавной буквы. Если упражнение похоже на одно из
  уже известных пользователю — используй точно такое же написание.
- Кардио, растяжку и всё, что нельзя выразить весом и повторениями, пропусти.
- Если в сообщении нет подходов (вопрос, приветствие, бессмыслица) — верни {"sets": []}.

Упражнения, которые уже есть у пользователя: {known}"""


async def parse_sets(text: str, known_exercises: list[str]) -> list[tuple[str, float, int]]:
    """Возвращает список (упражнение, вес, повторения). Пустой — если подходов нет."""
    known = ", ".join(known_exercises[:40]) or "пока нет"
    raw = await _chat(
        [
            {"role": "system", "content": PARSE_PROMPT.replace("{known}", known)},
            {"role": "user", "content": text},
        ],
        max_tokens=600,
        temperature=0,
    )
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        return []
    try:
        items = json.loads(match.group(0)).get("sets", [])
    except (json.JSONDecodeError, AttributeError):
        return []
    result = []
    for it in items[:15]:
        try:
            name = str(it["exercise"]).strip()
            weight = float(it["weight"])
            reps = int(it["reps"])
        except (KeyError, TypeError, ValueError):
            continue
        if name and 0 <= weight <= 1000 and 1 <= reps <= 1000:
            result.append((name, weight, reps))
    return result


# ---------- 2. Разбор тренировки и 3. ответы на вопросы ----------

COACH_PROMPT = """Ты — опытный тренер по силовым тренировкам, говоришь по-русски, дружелюбно и по делу.
У тебя есть история тренировок пользователя (вес в кг × повторения, 0 кг = свой вес).
Не используй Markdown, звёздочки и решётки — только обычный текст, эмодзи можно в меру.
Не выдумывай данные, которых нет в истории. Не давай медицинских диагнозов;
при боли советуй обратиться к врачу."""

REVIEW_TASK = """Разбери последнюю тренировку пользователя (она отмечена ниже) с учётом истории.
Ответ — до 900 символов, структура:
1) Итог одной фразой (объём, что получилось хорошо).
2) Прогресс: где выросли веса/повторения по сравнению с прошлыми разами, где застой.
3) Совет на следующую тренировку: конкретные веса и повторения по 1–3 упражнениям
   (правило: если все подходы выполнены на верхней границе повторений — +2,5 кг).
4) Чего не хватает в последние 2 недели (например, давно не было ног или спины), если это видно."""


async def review_workout(history: str, workout_day: str) -> str:
    return await _chat(
        [
            {"role": "system", "content": COACH_PROMPT},
            {"role": "user", "content": f"{REVIEW_TASK}\n\nПоследняя тренировка: {workout_day}\n\nИстория:\n{history}"},
        ],
        max_tokens=700,
    )


async def answer_question(question: str, history: str) -> str:
    return await _chat(
        [
            {"role": "system", "content": COACH_PROMPT + "\nОтвечай кратко: до 800 символов. "
             "Если вопрос не про тренировки, питание или восстановление — вежливо скажи, что помогаешь только с этим."},
            {"role": "user", "content": f"История тренировок:\n{history or 'пока пусто'}\n\nВопрос: {question}"},
        ],
        max_tokens=600,
    )
