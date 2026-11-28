"""Мини-приложение Telegram: данные для него и кнопка «📱 Дневник» в меню.

Страница (docs/index.html) статическая и лежит на GitHub Pages. Свежие данные бот кладёт
прямо в ссылку кнопки (#d=...), а подходы приложение возвращает через Telegram.WebApp.sendData.
Поэтому боту не нужен собственный веб-сервер — он может работать на домашнем компьютере.
"""
from __future__ import annotations

import base64
import json
import os
import zlib

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup, WebAppInfo

import database as db

WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
MAX_PAYLOAD = 2500  # символов в ссылке; если данных больше — урезаем историю


def _encode(obj) -> str:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode().rstrip("=")


def _w(x: float):
    return int(x) if float(x).is_integer() else round(x, 2)


async def build_payload(user_id: int) -> str:
    now = db.now_local()
    today_logs = await db.get_logs_for_day(user_id, now.date())
    recent = [name for name, _ in await db.get_recent_exercises(user_id, limit=12)]

    ex_rows = []
    for name in recent:
        sessions = await db.get_last_sessions(user_id, name, sessions=5)
        best = await db.get_best_set(user_id, name)
        last = sessions[0][1][-1] if sessions else best
        ex_rows.append([
            name, _w(last.weight), last.reps, _w(best.weight), best.reps, best.created_at[:10],
            [[day, ",".join(f"{_w(s.weight)}×{s.reps}" for s in sets)] for day, sets in sessions],
        ])

    def make(rows, sessions_n):
        rows = [r[:6] + [r[6][:sessions_n]] for r in rows]
        index = {r[0]: i for i, r in enumerate(rows)}
        today = []
        for log in today_logs:
            if log.exercise not in index:  # упражнение сегодня есть, а в урезанном списке нет
                index[log.exercise] = len(rows)
                rows.append([log.exercise, _w(log.weight), log.reps, _w(log.weight), log.reps, "", []])
            today.append([index[log.exercise], _w(log.weight), log.reps])
        return _encode({"t": int(now.timestamp()), "day": now.date().isoformat(), "ex": rows, "today": today[-60:]})

    # Урезаем, пока ссылка не станет достаточно короткой
    for n_ex, n_sess in ((12, 5), (10, 4), (8, 3), (6, 3), (5, 2), (3, 1), (0, 0)):
        payload = make(ex_rows[:n_ex], n_sess)
        if len(payload) <= MAX_PAYLOAD:
            return payload
    return payload


async def main_menu(user_id: int, buttons: list[list[str]]) -> ReplyKeyboardMarkup:
    rows = [[KeyboardButton(text=t) for t in row] for row in buttons]
    if WEBAPP_URL:
        url = f"{WEBAPP_URL.split('#')[0]}#d={await build_payload(user_id)}"
        rows.insert(0, [KeyboardButton(text="📱 Дневник", web_app=WebAppInfo(url=url))])
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        input_field_placeholder="Например: Жим лежа 80 10",
    )


def parse_web_app_data(raw: str) -> list[tuple[str, float, int]]:
    """Проверяет данные из приложения. Возвращает список (упражнение, вес, повторения)."""
    try:
        data = json.loads(raw)
        items = data["sets"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return []
    result = []
    for it in items[:30] if isinstance(items, list) else []:
        try:
            name, weight, reps = str(it[0]).strip(), float(it[1]), int(it[2])
        except (IndexError, TypeError, ValueError):
            continue
        if name and len(name) <= 60 and 0 <= weight <= 1000 and 1 <= reps <= 1000:
            result.append((name, weight, reps))
    return result
