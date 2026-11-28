"""Обработчики команд, кнопок и свободного ввода подходов."""
from __future__ import annotations

import re
from html import escape
from collections import OrderedDict
from datetime import datetime

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

import ai
import database as db
import webapp
from aiogram.enums import ChatAction

router = Router()

BTN_ADD = "➕ Записать подход"
BTN_TODAY = "📊 Статистика за сегодня"
BTN_PROGRESS = "📈 Прогресс по упражнению"
BTN_COACH = "🤖 Разбор тренировки"



async def main_menu(user_id: int) -> ReplyKeyboardMarkup:
    """Главное меню. Если задан WEBAPP_URL — сверху кнопка мини-приложения со свежими данными."""
    if webapp.WEBAPP_URL:
        buttons = [[BTN_TODAY, BTN_PROGRESS], [BTN_COACH]]
    else:
        buttons = [[BTN_ADD], [BTN_TODAY, BTN_PROGRESS], [BTN_COACH]]
    return await webapp.main_menu(user_id, buttons)

FORMAT_HINT = (
    "Отправьте подход в формате <b>Упражнение Вес Повторения</b>, например:\n"
    "• <code>Жим лежа 80 10</code>\n"
    "• <code>Присед 102,5 8</code>\n"
    "• <code>Подтягивания 0 12</code> — для упражнений со своим весом укажите 0"
)

AI_HINT = (
    "🤖 С ИИ можно писать как удобно: <code>сделал жим 3 по 10 на 80</code>.\n"
    "А вопрос, который заканчивается на «?», уйдёт тренеру: <code>чем заменить присед?</code>"
)

MAX_NAME_LEN = 60
MAX_WEIGHT = 1000
MAX_REPS = 1000

# «Название» + вес (целый/дробный, точка или запятая, опционально «кг») +
# необязательный разделитель «x/х/×/*» + повторения (опционально «повт»/«раз»).
SET_RE = re.compile(
    r"^(?P<name>.+?)\s+"
    r"(?P<weight>\d+(?:[.,]\d+)?)\s*(?:кг|kg)?"
    r"\s*(?:[xхX×*]\s*|\s+)"
    r"(?P<reps>\d+)\s*(?:повт\.?|повторений|раз|reps)?\s*$",
    re.IGNORECASE,
)


class ParseError(ValueError):
    pass


def normalize_exercise(name: str) -> str:
    """«  жим   ЛЕЖА » -> «Жим лежа»."""
    return " ".join(name.split()).capitalize()


def h(text: str) -> str:
    """Экранирует пользовательский текст для HTML-разметки Telegram."""
    return escape(text, quote=False)


def parse_set(text: str) -> tuple[str, float, int]:
    """Разбирает строку вида «Жим лежа 80 10». Бросает ParseError с пояснением."""
    match = SET_RE.match(text.strip())
    if not match:
        if re.match(r"^.*[^\W\d_].*\s\d+(?:[.,]\d+)?\s*(?:кг|kg)?$", text.strip(), re.I):
            raise ParseError("Похоже, вы не указали количество повторений.")
        if re.match(r"^[^\W\d_][\w\s-]*$", text.strip()):
            raise ParseError("Не хватает веса и количества повторений.")
        raise ParseError("Не получилось разобрать запись.")
    name = normalize_exercise(match["name"])
    if not re.search(r"[^\W\d_]", name):
        raise ParseError("В названии упражнения должна быть хотя бы одна буква.")
    if len(name) > MAX_NAME_LEN:
        raise ParseError(f"Слишком длинное название (максимум {MAX_NAME_LEN} символов).")
    weight = float(match["weight"].replace(",", "."))
    reps = int(match["reps"])
    if weight > MAX_WEIGHT:
        raise ParseError(f"Вес выглядит подозрительно большим (больше {MAX_WEIGHT} кг).")
    if not 1 <= reps <= MAX_REPS:
        raise ParseError("Количество повторений должно быть от 1 до 1000.")
    return name, weight, reps


def fmt_weight(w: float) -> str:
    return f"{w:g}".replace(".", ",")


def fmt_number(n: float) -> str:
    """2160 -> «2 160», 1234.5 -> «1 234,5»."""
    whole = f"{n:,.1f}".rstrip("0").rstrip(".")
    return whole.replace(",", " ").replace(".", ",")


def fmt_date(iso_day: str) -> str:
    return datetime.strptime(iso_day, "%Y-%m-%d").strftime("%d.%m.%Y")


def undo_keyboard(log_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(text="❌ Отменить последнюю запись", callback_data=f"undo:{log_id}")
        ]]
    )


# ---------- Команды ----------

@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await db.ensure_user(message.from_user.id, message.from_user.username)
    await message.answer(
        "Привет! 💪 Я помогу записывать тренировки прямо в зале.\n\n"
        "Просто отправь подход сообщением — кнопку нажимать не обязательно.\n\n"
        + FORMAT_HINT
        + ("\n\n" + AI_HINT if ai.enabled() else ""),
        reply_markup=await main_menu(message.from_user.id),
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        FORMAT_HINT
        + "\n\nКнопки меню:\n"
        f"{BTN_TODAY} — все подходы за сегодня и тоннаж\n"
        f"{BTN_PROGRESS} — рекорд и последние тренировки по упражнению\n"
        f"{BTN_COACH} — ИИ-тренер разберёт последнюю тренировку и подскажет веса\n\n"
        + AI_HINT,
        reply_markup=await main_menu(message.from_user.id),
    )


# ---------- Кнопки главного меню ----------

@router.message(F.text == BTN_ADD)
async def btn_add(message: Message) -> None:
    await message.answer("Введите подход 👇\n\n" + FORMAT_HINT, reply_markup=await main_menu(message.from_user.id))


@router.message(F.text == BTN_TODAY)
async def btn_today(message: Message) -> None:
    today = db.now_local().date()
    logs = await db.get_logs_for_day(message.from_user.id, today)
    if not logs:
        await message.answer(
            "Сегодня ещё нет записанных подходов.\n\n" + FORMAT_HINT, reply_markup=await main_menu(message.from_user.id)
        )
        return

    grouped: OrderedDict[str, list[db.LogEntry]] = OrderedDict()
    for log in logs:
        grouped.setdefault(log.exercise, []).append(log)

    lines = [f"📅 Тренировка за {today.strftime('%d.%m.%Y')}:", ""]
    for exercise, sets in grouped.items():
        lines.append(f"🏋️ <b>{h(exercise)}</b>:")
        lines.extend(f"• {fmt_weight(s.weight)} кг × {s.reps}" for s in sets)
        lines.append("")
    tonnage = sum(log.weight * log.reps for log in logs)
    lines.append(f"Общий тоннаж: <b>{fmt_number(tonnage)} кг</b>")
    await message.answer("\n".join(lines), reply_markup=await main_menu(message.from_user.id))


@router.message(F.text == BTN_PROGRESS)
async def btn_progress(message: Message) -> None:
    exercises = await db.get_recent_exercises(message.from_user.id, limit=10)
    if not exercises:
        await message.answer(
            "Пока нет ни одной записи. Начните с первого подхода!\n\n" + FORMAT_HINT,
            reply_markup=await main_menu(message.from_user.id),
        )
        return
    # В callback_data кладём id записи: название на кириллице может не влезть в 64 байта.
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=name, callback_data=f"prog:{log_id}")]
            for name, log_id in exercises
        ]
    )
    await message.answer("Выберите упражнение:", reply_markup=kb)


@router.message(F.text == BTN_COACH)
async def btn_coach(message: Message) -> None:
    user_id = message.from_user.id
    if not ai.enabled():
        await message.answer("ИИ-тренер не подключён: добавьте OPENROUTER_API_KEY в файл .env.")
        return
    day = await db.get_last_workout_day(user_id)
    if day is None:
        await message.answer("Сначала запишите хотя бы одну тренировку — потом будет что разобрать. 💪")
        return
    await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    history = await db.get_history_text(user_id, days=30)
    try:
        text = await ai.review_workout(history, day)
    except ai.AIError as e:
        await message.answer(f"⚠️ {h(str(e))}")
        return
    await message.answer(f"🤖 <b>Разбор тренировки {fmt_date(day)}</b>\n\n{h(text)[:3800]}", reply_markup=await main_menu(message.from_user.id))


# ---------- Inline-кнопки ----------

@router.callback_query(F.data.startswith("undor:"))
async def cb_undo_range(callback: CallbackQuery) -> None:
    first, last = map(int, callback.data.split(":", 1)[1].split("-"))
    count = await db.delete_logs_range(callback.from_user.id, first, last)
    if count == 0:
        await callback.answer("Эти записи уже удалены.")
        await callback.message.edit_reply_markup(reply_markup=None)
        return
    await callback.message.edit_text(f"🗑 Отменено подходов: {count}")
    await callback.answer("Записи удалены")


@router.callback_query(F.data.startswith("undo:"))
async def cb_undo(callback: CallbackQuery) -> None:
    log_id = int(callback.data.split(":", 1)[1])
    deleted = await db.delete_log(callback.from_user.id, log_id)
    if deleted is None:
        await callback.answer("Эта запись уже удалена.", show_alert=False)
        await callback.message.edit_reply_markup(reply_markup=None)
        return
    await callback.message.edit_text(
        f"🗑 Отменено: <s>{h(deleted.exercise)} — {fmt_weight(deleted.weight)} кг × {deleted.reps} повт.</s>"
    )
    await callback.answer("Запись удалена")


@router.callback_query(F.data.startswith("prog:"))
async def cb_progress(callback: CallbackQuery) -> None:
    user_id = callback.from_user.id
    exercise = await db.get_exercise_by_log_id(user_id, int(callback.data.split(":", 1)[1]))
    if exercise is None:
        await callback.answer("Упражнение не найдено — откройте список заново.", show_alert=True)
        return

    best = await db.get_best_set(user_id, exercise)
    sessions = await db.get_last_sessions(user_id, exercise, sessions=5)

    lines = [f"📈 <b>{h(exercise)}</b>", ""]
    if best:
        lines.append(
            f"🏆 Лучший результат: <b>{fmt_weight(best.weight)} кг × {best.reps}</b> "
            f"({fmt_date(best.created_at[:10])})"
        )
        lines.append("")
    lines.append("Последние тренировки:")
    for day, sets in sessions:
        sets_str = ", ".join(f"{fmt_weight(s.weight)}×{s.reps}" for s in sets)
        lines.append(f"• {fmt_date(day)}: {sets_str}")

    await callback.message.answer("\n".join(lines))
    await callback.answer()


# ---------- Быстрый ввод подхода (любой другой текст) ----------

QUESTION_WORDS = ("как ", "что ", "чем ", "почему", "зачем", "сколько", "какой", "какая", "какие",
                  "можно ли", "стоит ли", "нужно ли", "когда ", "где ")


def is_question(text: str) -> bool:
    t = text.strip().lower()
    return t.endswith("?") or t.startswith(QUESTION_WORDS)


async def save_and_confirm(message: Message, sets: list[tuple[str, float, int]]) -> None:
    user_id = message.from_user.id
    await db.ensure_user(user_id, message.from_user.username)
    ids = []
    for exercise, weight, reps in sets:
        ids.append(await db.add_log(user_id, normalize_exercise(exercise), weight, reps))
    if len(sets) == 1:
        exercise, weight, reps = sets[0]
        exercise = normalize_exercise(exercise)
        set_no = await db.count_sets_today(user_id, exercise)
        await message.answer(
            f"✅ Записано: {h(exercise)} — {fmt_weight(weight)} кг × {reps} повт. "
            f"(Подход №{set_no} за сегодня)",
            reply_markup=undo_keyboard(ids[0]),
        )
        return
    lines = [f"✅ Записано подходов: {len(sets)}"]
    lines += [f"• {h(normalize_exercise(e))} — {fmt_weight(w)} кг × {r}" for e, w, r in sets]
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="❌ Отменить эти записи", callback_data=f"undor:{min(ids)}-{max(ids)}")
    ]])
    await message.answer("\n".join(lines), reply_markup=kb)


@router.message(F.text)
async def quick_log(message: Message) -> None:
    text = message.text
    if text.startswith("/"):
        await message.answer("Неизвестная команда. Попробуйте /help.")
        return

    # 1. Вопрос тренеру
    if is_question(text) and not SET_RE.match(text.strip()):
        if not ai.enabled():
            await message.answer("Отвечать на вопросы я смогу, когда в .env будет ключ OPENROUTER_API_KEY.\n\n" + FORMAT_HINT)
            return
        await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
        history = await db.get_history_text(message.from_user.id, days=30)
        try:
            answer = await ai.answer_question(text, history)
        except ai.AIError as e:
            await message.answer(f"⚠️ {h(str(e))}")
            return
        await message.answer(f"🤖 {h(answer)[:3800]}", reply_markup=await main_menu(message.from_user.id))
        return

    # 2. Строгий формат «Название Вес Повторения» — без ИИ, мгновенно
    try:
        await save_and_confirm(message, [parse_set(text)])
        return
    except ParseError as e:
        parse_error = e

    # 3. Свободный текст — разбирает ИИ
    if not ai.enabled():
        await message.answer(f"🤔 {parse_error}\n\n{FORMAT_HINT}", reply_markup=await main_menu(message.from_user.id))
        return
    await message.bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    known = [name for name, _ in await db.get_recent_exercises(message.from_user.id, limit=40)]
    try:
        sets = await ai.parse_sets(text, known)
    except ai.AIError as e:
        await message.answer(f"⚠️ {h(str(e))}\n\n{FORMAT_HINT}", reply_markup=await main_menu(message.from_user.id))
        return
    if not sets:
        await message.answer(
            "🤔 Не нашёл в сообщении подходов.\n\n" + FORMAT_HINT + "\n\n" + AI_HINT,
            reply_markup=await main_menu(message.from_user.id),
        )
        return
    await save_and_confirm(message, sets)


@router.message(F.web_app_data)
async def from_web_app(message: Message) -> None:
    sets = webapp.parse_web_app_data(message.web_app_data.data)
    if not sets:
        await message.answer("Не удалось прочитать данные из приложения. Попробуйте ещё раз.",
                             reply_markup=await main_menu(message.from_user.id))
        return
    await save_and_confirm(message, sets)
    # Обновляем кнопку «📱 Дневник», чтобы в приложении сразу были свежие данные
    await message.answer("📱 Дневник обновлён", reply_markup=await main_menu(message.from_user.id))


@router.message()
async def fallback(message: Message) -> None:
    await message.answer("Я понимаю только текст. 🙂\n\n" + FORMAT_HINT, reply_markup=await main_menu(message.from_user.id))
