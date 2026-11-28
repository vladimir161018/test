"""Работа с SQLite: создание таблиц и все запросы к базе."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

import aiosqlite

DB_PATH = os.getenv("DB_PATH", "workouts.db")
TZ = ZoneInfo(os.getenv("TIMEZONE", "Europe/Moscow"))

DT_FORMAT = "%Y-%m-%d %H:%M:%S"


def now_local() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None)


@dataclass
class LogEntry:
    id: int
    user_id: int
    exercise: str
    weight: float
    reps: int
    created_at: str


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id    INTEGER PRIMARY KEY,
    username   TEXT,
    created_at DATETIME NOT NULL
);

CREATE TABLE IF NOT EXISTS logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    exercise   TEXT    NOT NULL,
    weight     REAL    NOT NULL DEFAULT 0,
    reps       INTEGER NOT NULL,
    created_at DATETIME NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_logs_user_date ON logs(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_logs_user_exercise ON logs(user_id, exercise);
"""


def _connect() -> aiosqlite.Connection:
    return aiosqlite.connect(DB_PATH)


async def init_db() -> None:
    async with _connect() as db:
        await db.executescript(SCHEMA)
        await db.commit()


async def ensure_user(user_id: int, username: str | None) -> None:
    async with _connect() as db:
        await db.execute(
            """
            INSERT INTO users (user_id, username, created_at) VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET username = excluded.username
            """,
            (user_id, username, now_local().strftime(DT_FORMAT)),
        )
        await db.commit()


async def add_log(user_id: int, exercise: str, weight: float, reps: int) -> int:
    """Сохраняет подход и возвращает его id."""
    async with _connect() as db:
        cur = await db.execute(
            "INSERT INTO logs (user_id, exercise, weight, reps, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, exercise, weight, reps, now_local().strftime(DT_FORMAT)),
        )
        await db.commit()
        return cur.lastrowid


async def delete_log(user_id: int, log_id: int) -> LogEntry | None:
    """Удаляет запись пользователя по id. Возвращает удалённую запись или None."""
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM logs WHERE id = ? AND user_id = ?", (log_id, user_id)
        )
        row = await cur.fetchone()
        if row is None:
            return None
        await db.execute("DELETE FROM logs WHERE id = ?", (log_id,))
        await db.commit()
        return LogEntry(**dict(row))


async def count_sets_today(user_id: int, exercise: str) -> int:
    day = now_local().date().isoformat()
    async with _connect() as db:
        cur = await db.execute(
            "SELECT COUNT(*) FROM logs WHERE user_id = ? AND exercise = ? AND date(created_at) = ?",
            (user_id, exercise, day),
        )
        (count,) = await cur.fetchone()
        return count


async def get_logs_for_day(user_id: int, day: date) -> list[LogEntry]:
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM logs WHERE user_id = ? AND date(created_at) = ? ORDER BY id",
            (user_id, day.isoformat()),
        )
        return [LogEntry(**dict(r)) for r in await cur.fetchall()]


async def get_recent_exercises(user_id: int, limit: int = 10) -> list[tuple[str, int]]:
    """Последние уникальные упражнения: [(название, id последней записи)]."""
    async with _connect() as db:
        cur = await db.execute(
            """
            SELECT exercise, MAX(id) AS last_id FROM logs
            WHERE user_id = ?
            GROUP BY exercise
            ORDER BY last_id DESC
            LIMIT ?
            """,
            (user_id, limit),
        )
        return [(r[0], r[1]) for r in await cur.fetchall()]


async def get_exercise_by_log_id(user_id: int, log_id: int) -> str | None:
    async with _connect() as db:
        cur = await db.execute(
            "SELECT exercise FROM logs WHERE id = ? AND user_id = ?", (log_id, user_id)
        )
        row = await cur.fetchone()
        return row[0] if row else None


async def get_best_set(user_id: int, exercise: str) -> LogEntry | None:
    """Лучший подход: максимальный вес, при равенстве — больше повторений."""
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT * FROM logs WHERE user_id = ? AND exercise = ?
            ORDER BY weight DESC, reps DESC, id ASC LIMIT 1
            """,
            (user_id, exercise),
        )
        row = await cur.fetchone()
        return LogEntry(**dict(row)) if row else None


async def get_last_sessions(
    user_id: int, exercise: str, sessions: int = 5
) -> list[tuple[str, list[LogEntry]]]:
    """Последние N тренировочных дней по упражнению: [(дата 'YYYY-MM-DD', [подходы])]."""
    async with _connect() as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            SELECT DISTINCT date(created_at) AS d FROM logs
            WHERE user_id = ? AND exercise = ?
            ORDER BY d DESC LIMIT ?
            """,
            (user_id, exercise, sessions),
        )
        days = [r["d"] for r in await cur.fetchall()]
        result = []
        for d in days:
            cur = await db.execute(
                """
                SELECT * FROM logs WHERE user_id = ? AND exercise = ? AND date(created_at) = ?
                ORDER BY id
                """,
                (user_id, exercise, d),
            )
            result.append((d, [LogEntry(**dict(r)) for r in await cur.fetchall()]))
        return result


async def delete_logs_range(user_id: int, first_id: int, last_id: int) -> int:
    """Удаляет записи пользователя с id в диапазоне. Возвращает число удалённых."""
    async with _connect() as db:
        cur = await db.execute(
            "DELETE FROM logs WHERE user_id = ? AND id BETWEEN ? AND ?",
            (user_id, first_id, last_id),
        )
        await db.commit()
        return cur.rowcount


async def get_last_workout_day(user_id: int) -> str | None:
    """Дата последней тренировки 'YYYY-MM-DD' или None."""
    async with _connect() as db:
        cur = await db.execute(
            "SELECT date(MAX(created_at)) FROM logs WHERE user_id = ?", (user_id,)
        )
        (day,) = await cur.fetchone()
        return day


async def get_history_text(user_id: int, days: int = 30, max_lines: int = 60) -> str:
    """Компактная история за N дней для ИИ: по строке на (день, упражнение)."""
    async with _connect() as db:
        cur = await db.execute(
            """
            SELECT date(created_at) AS d, exercise,
                   group_concat(printf('%g×%d', weight, reps), ', ') AS sets
            FROM (SELECT * FROM logs WHERE user_id = ? AND created_at >= date(?, ?) ORDER BY id)
            GROUP BY d, exercise
            ORDER BY d DESC, MIN(id)
            LIMIT ?
            """,
            (user_id, now_local().strftime(DT_FORMAT), f"-{days} days", max_lines),
        )
        rows = await cur.fetchall()
    return "\n".join(f"{d}: {ex} — {sets}" for d, ex, sets in reversed(rows))
