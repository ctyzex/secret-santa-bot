
import asyncio
import os
import random

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage

from supabase import create_client
from aiohttp import web


TOKEN = os.getenv("BOT_TOKEN")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

if not TOKEN or not SUPABASE_URL or not SUPABASE_KEY:
    raise RuntimeError("Не заданы переменные окружения!")

db = create_client(SUPABASE_URL, SUPABASE_KEY)

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())


class CreateGame(StatesGroup):
    title = State()


class SetWish(StatesGroup):
    wish = State()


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


async def db_call(function):
    return await asyncio.to_thread(function)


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

        result = await db_call(
            lambda: db.table("games")
            .select("*")
            .eq("id", game_id)
            .execute()
        )

        if not result.data:
            await message.answer("Игра не найдена.")
            return

        game = result.data[0]

        if game["status"] != "open":
            await message.answer("Регистрация уже закрыта.")
            return

        await db_call(
            lambda: db.table("players").upsert(
                {
                    "game_id": game_id,
                    "user_id": message.from_user.id,
                    "name": message.from_user.full_name
                },
                on_conflict="game_id,user_id",
                ignore_duplicates=True
            ).execute()
        )

        await state.set_state(SetWish.wish)
        await state.update_data(wish_game_id=game_id)

        await message.answer(
            f"🎅 Ты участвуешь в игре «{game['title']}»!\n\n"
            "💌 Напиши свои пожелания к подарку одним сообщением."
        )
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

    await callback.message.answer(
        "🎄 Как назовём твою игру?\n"
        "Например: Новый год 2027"
    )
    await callback.answer()


@dp.message(CreateGame.title)
async def game_title(message: Message, state: FSMContext):
    title = (message.text or "").strip()

    if not title or len(title) > 60:
        await message.answer(
            "Название должно быть от 1 до 60 символов."
        )
        return

    result = await db_call(
        lambda: db.table("games").insert({
            "owner": message.from_user.id,
            "title": title
        }).execute()
    )

    game_id = result.data[0]["id"]

    await state.clear()

    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=join_{game_id}"

    await message.answer(
        f"🎉 Игра «{title}» создана!\n\n"
        "👥 Количество участников не ограничено.\n\n"
        f"🔗 Ссылка для друзей:\n{link}\n\n"
        "Отправь ссылку друзьям!",
        reply_markup=menu()
    )


@dp.message(SetWish.wish)
async def save_wish(message: Message, state: FSMContext):
    data = await state.get_data()
    game_id = data["wish_game_id"]

    wish = (message.text or "").strip()[:1000]

    await db_call(
        lambda: db.table("players")
        .update({"wish": wish})
        .eq("game_id", game_id)
        .eq("user_id", message.from_user.id)
        .execute()
    )

    await state.clear()

    await message.answer(
        "🎁 Пожелания сохранены!\n"
        "Теперь жди начала жеребьёвки."
    )


@dp.callback_query(F.data == "mygames")
async def my_games(callback: CallbackQuery):
    result = await db_call(
        lambda: db.table("games")
        .select("*")
        .eq("owner", callback.from_user.id)
        .order("id", desc=True)
        .execute()
    )

    if not result.data:
        await callback.message.answer(
            "У тебя пока нет созданных игр."
        )
        await callback.answer()
        return

    for game in result.data:
        game_id = game["id"]

        players_result = await db_call(
            lambda: db.table("players")
            .select("user_id")
            .eq("game_id", game_id)
            .execute()
        )

        count = len(players_result.data)

        buttons = []

        if game["status"] == "open":
            buttons.append([
                InlineKeyboardButton(
                    text="🎲 Провести жеребьёвку",
                    callback_data=f"draw:{game_id}"
                )
            ])

        await callback.message.answer(
            f"🎄 {game['title']}\n"
            f"👥 Участников: {count}\n"
            f"Статус: {'Открыта' if game['status'] == 'open' else 'Завершена'}",
            reply_markup=(
                InlineKeyboardMarkup(inline_keyboard=buttons)
                if buttons else None
            )
        )

    await callback.answer()


@dp.callback_query(F.data.startswith("draw:"))
async def draw(callback: CallbackQuery):
    try:
        game_id = int(callback.data.split(":")[1])
    except ValueError:
        await callback.answer("Некорректная игра.", show_alert=True)
        return

    result = await db_call(
        lambda: db.table("games")
        .select("*")
        .eq("id", game_id)
        .execute()
    )

    if not result.data:
        await callback.answer("Игра не найдена.", show_alert=True)
        return

    game = result.data[0]

    if game["owner"] != callback.from_user.id:
        await callback.answer("Это не твоя игра!", show_alert=True)
        return

    if game["status"] != "open":
        await callback.answer(
            "Жеребьёвка уже проведена.",
            show_alert=True
        )
        return

    result = await db_call(
        lambda: db.table("players")
        .select("*")
        .eq("game_id", game_id)
        .execute()
    )

    players = result.data

    if len(players) < 2:
        await callback.answer(
            "Нужно хотя бы 2 участника.",
            show_alert=True
        )
        return

    shuffled = players[:]
    random.shuffle(shuffled)

    # Случайная циклическая перестановка:
    # никто не получает самого себя.
    assignments = shuffled[1:] + shuffled[:1]

    # Сохраняем результаты жеребьёвки.
    for giver, receiver in zip(shuffled, assignments):
        await db_call(
            lambda giver=giver, receiver=receiver:
            db.table("players")
            .update({
                "receiver_user_id": receiver["user_id"]
            })
            .eq("game_id", game_id)
            .eq("user_id", giver["user_id"])
            .execute()
        )

    await db_call(
        lambda: db.table("games")
        .update({"status": "finished"})
        .eq("id", game_id)
        .execute()
    )

    sent = 0

    for giver, receiver in zip(shuffled, assignments):
        wish = receiver.get("wish") or "Пожелания не указаны."

        try:
            await bot.send_message(
                giver["user_id"],
                f"🎅 Жеребьёвка игры «{game['title']}» завершена!\n\n"
                f"🎁 Ты даришь подарок: {receiver['name']}\n\n"
                f"💌 Пожелания получателя:\n{wish}\n\n"
                "Тссс... никому не рассказывай!"
            )
            sent += 1
        except Exception:
            pass

    await callback.message.answer(
        "🎉 Жеребьёвка завершена!\n"
        f"Уведомления отправлены: {sent}/{len(players)}."
    )

    await callback.answer()


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Действие отменено.",
        reply_markup=menu()
    )


async def health(request):
    return web.Response(text="Secret Santa bot is running!")


async def main():
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)

    runner = web.AppRunner(app)
    await runner.setup()

    port = int(os.getenv("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

    print("Secret Santa запущен!")

    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
