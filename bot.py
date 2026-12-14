
import asyncio
import random
import os
import aiosqlite

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage

TOKEN = os.getenv("BOT_TOKEN")
DB = "santa.db"
MAX_PLAYERS = 13

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())


class CreateGame(StatesGroup):
    title = State()


def menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text="🎄 Создать игру",
            callback_data="create"
        )],
        [InlineKeyboardButton(
            text="🎁 Мои игры",
            callback_data="mygames"
        )]
    ])


async def init_db():
    async with aiosqlite.connect(DB) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS games (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner INTEGER,
                title TEXT,
                status TEXT DEFAULT 'open'
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS players (
                game_id INTEGER,
                user_id INTEGER,
                name TEXT,
                wish TEXT DEFAULT '',
                PRIMARY KEY (game_id, user_id)
            )
        """)
        await db.commit()


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()

    args = message.text.split(maxsplit=1)

    if len(args) > 1 and args[1].startswith("join_"):
        try:
            game_id = int(args[1][5:])
        except ValueError:
            await message.answer("Некорректная ссылка.")
            return

        async with aiosqlite.connect(DB) as db:
            cursor = await db.execute(
                "SELECT title, status FROM games WHERE id=?",
                (game_id,)
            )
            game = await cursor.fetchone()

            if not game:
                await message.answer("Игра не найдена.")
                return

            if game[1] != "open":
                await message.answer("Регистрация уже закрыта.")
                return

            cursor = await db.execute(
                "SELECT COUNT(*) FROM players WHERE game_id=?",
                (game_id,)
            )
            count = (await cursor.fetchone())[0]

            if count >= MAX_PLAYERS:
                await message.answer("В этой игре уже 13 участников.")
                return

            await db.execute("""
                INSERT OR IGNORE INTO players
                (game_id, user_id, name)
                VALUES (?, ?, ?)
            """, (game_id, message.from_user.id,
                  message.from_user.full_name))
            await db.commit()

            cursor = await db.execute(
                "SELECT COUNT(*) FROM players WHERE game_id=?",
                (game_id,)
            )
            count = (await cursor.fetchone())[0]

        await message.answer(
            f"🎅 Ты участвуешь в игре «{game[0]}»!\n"
            f"Участников: {count}/{MAX_PLAYERS}\n\n"
            "Напиши свои пожелания к подарку одним сообщением."
        )
        await state.set_state(CreateGame.title)
        await state.update_data(wish_game_id=game_id)
        return

    await message.answer(
        "🎅 Добро пожаловать в Secret Santa!\n\n"
        "Создавай игру, приглашай друзей и устраивай "
        "тайный обмен подарками!",
        reply_markup=menu()
    )


@dp.callback_query(F.data == "create")
async def create_game(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(CreateGame.title)
    await state.update_data(creating=True)

    await callback.message.answer(
        "🎄 Как назовём твою игру?\n"
        "Например: Новый год 2027"
    )
    await callback.answer()


@dp.message(CreateGame.title)
async def game_title(message: Message, state: FSMContext):
    data = await state.get_data()

    if data.get("wish_game_id"):
        game_id = data["wish_game_id"]
        wish = message.text or ""

        async with aiosqlite.connect(DB) as db:
            await db.execute(
                "UPDATE players SET wish=? WHERE game_id=? AND user_id=?",
                (wish[:1000], game_id, message.from_user.id)
            )
            await db.commit()

        await state.clear()
        await message.answer(
            "🎁 Пожелания сохранены! Жди начала жеребьёвки."
        )
        return

    title = (message.text or "").strip()

    if not title or len(title) > 60:
        await message.answer("Название должно быть от 1 до 60 символов.")
        return

    async with aiosqlite.connect(DB) as db:
        cursor = await db.execute(
            "INSERT INTO games (owner, title) VALUES (?, ?)",
            (message.from_user.id, title)
        )
        game_id = cursor.lastrowid
        await db.commit()

    await state.clear()

    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=join_{game_id}"

    await message.answer(
        f"🎉 Игра «{title}» создана!\n\n"
        f"👥 Максимум участников: {MAX_PLAYERS}\n"
        f"🔗 Ссылка для друзей:\n{link}\n\n"
        "Отправь ссылку участникам. "
        "Когда все зарегистрируются, проведи жеребьёвку.",
        reply_markup=menu()
    )


@dp.callback_query(F.data == "mygames")
async def my_games(callback: CallbackQuery):
    async with aiosqlite.connect(DB) as db:
        cursor = await db.execute(
            "SELECT id, title, status FROM games WHERE owner=?",
            (callback.from_user.id,)
        )
        games = await cursor.fetchall()

    if not games:
        await callback.message.answer("У тебя пока нет созданных игр.")
    else:
        for game_id, title, status in games:
            async with aiosqlite.connect(DB) as db:
                cursor = await db.execute(
                    "SELECT COUNT(*) FROM players WHERE game_id=?",
                    (game_id,)
                )
                count = (await cursor.fetchone())[0]

            buttons = []
            if status == "open":
                buttons.append([InlineKeyboardButton(
                    text="🎲 Провести жеребьёвку",
                    callback_data=f"draw:{game_id}"
                )])

            await callback.message.answer(
                f"🎄 {title}\n"
                f"👥 Участников: {count}/{MAX_PLAYERS}\n"
                f"Статус: {'Открыта' if status == 'open' else 'Завершена'}",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons)
                if buttons else None
            )

    await callback.answer()


@dp.callback_query(F.data.startswith("draw:"))
async def draw(callback: CallbackQuery):
    game_id = int(callback.data.split(":")[1])

    async with aiosqlite.connect(DB) as db:
        cursor = await db.execute(
            "SELECT owner, title, status FROM games WHERE id=?",
            (game_id,)
        )
        game = await cursor.fetchone()

        if not game or game[0] != callback.from_user.id:
            await callback.answer("Это не твоя игра!", show_alert=True)
            return

        if game[2] != "open":
            await callback.answer("Жеребьёвка уже проведена.", show_alert=True)
            return

        cursor = await db.execute(
            "SELECT user_id, name, wish FROM players WHERE game_id=?",
            (game_id,)
        )
        players = await cursor.fetchall()

        if len(players) < 2:
            await callback.answer(
                "Нужно хотя бы 2 участника.", show_alert=True
            )
            return

        shuffled = players[:]
        random.shuffle(shuffled)

        attempts = 0
        while any(
            players[i][0] == shuffled[i][0] for i in range(len(players))
        ):
            random.shuffle(shuffled)
            attempts += 1
            if attempts > 10000:
                await callback.answer("Ошибка жеребьёвки.", show_alert=True)
                return

        await db.execute(
            "UPDATE games SET status='finished' WHERE id=?",
            (game_id,)
        )
        await db.commit()

    sent = 0

    for giver, receiver in zip(players, shuffled):
        wish = receiver[2] or "Пожелания не указаны."
        try:
            await bot.send_message(
                giver[0],
                f"🎅 Жеребьёвка игры «{game[1]}» завершена!\n\n"
                f"🎁 Ты даришь подарок: {receiver[1]}\n\n"
                f"💌 Пожелания получателя:\n{wish}\n\n"
                "Тссс... никому не рассказывай!"
            )
            sent += 1
        except Exception:
            pass

    await callback.message.answer(
        f"🎉 Жеребьёвка завершена!\n"
        f"Уведомления отправлены: {sent}/{len(players)}.\n\n"
        "Если кто-то не получил сообщение, попроси его "
        "открыть бота через /start."
    )
    await callback.answer()


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Действие отменено.", reply_markup=menu())


async def main():
    if not TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN!")

    await init_db()
    print("Secret Santa запущен!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
