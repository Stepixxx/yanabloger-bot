import asyncio
import base64
import logging
import os
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import (
    Message,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    WebAppInfo,
)
from dotenv import load_dotenv
from openai import AsyncOpenAI

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")


# Ссылка на приложение берётся из переменной окружения WEB_APP_URL
WEBAPP_URL = os.getenv("WEB_APP_URL", "https://yanabloger-bot.onrender.com/static/index.html")

if not TOKEN or not GROQ_KEY:
    raise ValueError("Не найдены BOT_TOKEN или GROQ_API_KEY в .env!")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).parent.resolve()
STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(exist_ok=True)

bot = Bot(token=TOKEN)
dp = Dispatcher()
client = AsyncOpenAI(
    api_key=GROQ_KEY,
    base_url="https://api.groq.com/openai/v1"
)


async def generate_post_ideas(image_bytes: bytes, num_ideas: int) -> str:
    image_base64 = base64.b64encode(image_bytes).decode("utf-8")

    prompt = (
        "Ты SMM-стратег для Instagram. Проанализируй изображение и придумай "
        f"{num_ideas} РАЗНООБРАЗНЫХ идей для постов на его основе. "
        "Форматы должны отличаться: карусель, сторис-опрос, рилс, личный текст, "
        "полезный разбор и т.д. Для каждой идеи укажи формат и суть в 1-2 предложениях. "
        "Отвечай на русском языке, нумерованным списком."
    )

    response = await client.chat.completions.create(
        model="qwen/qwen3.8-27b",
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"},
                    },
                ],
            }
        ],
    )
    return response.choices[0].message.content


@dp.message(CommandStart())
async def cmd_start(message: Message):
    # Берём URL из переменной окружения Render
    web_app_url = os.getenv("WEB_APP_URL")
    
    if not web_app_url:
        await message.answer("⚠️ Ошибка: не настроен адрес приложения.")
        return
    
    try:
        web_app_info = WebAppInfo(url=web_app_url)
        
        button = InlineKeyboardButton(
            text="✨ Открыть Генератор Тем",
            web_app=web_app_info
        )
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[button]])
        
        await message.answer(
            "Привет! Я могу помочь тебе найти идеи для Instagram.\nНажми кнопку ниже:",
            reply_markup=keyboard
        )
        
    except Exception as e:
        print(f"Ошибка при отправке сообщения: {e}")
        await message.answer("Произошла техническая ошибка.")


async def handle_upload(request: web.Request):
    try:
        data = await request.post()
        file = data.get("photo")
        num_ideas_str = data.get("num_ideas", "5")

        if not file:
            return web.json_response({"error": "No photo uploaded"}, status=400)

        try:
            num_ideas = int(num_ideas_str)
        except ValueError:
            num_ideas = 5
        num_ideas = max(1, min(num_ideas, 10))

        # ПРАВИЛЬНО: синхронный read() у внутреннего потока, БЕЗ await
        image_data = file.file.read()
        logger.info(f"Получено фото: {len(image_data)} байт")

        ideas = await generate_post_ideas(image_data, num_ideas)
        return web.json_response({"status": "success", "ideas": ideas})

    except Exception as e:
        logger.error(f"Ошибка в handle_upload: {e}", exc_info=True)
        return web.json_response({"error": str(e)}, status=500)


async def init_webapp():
    # client_max_size=20MB — разрешаем загружать фото с телефона
    app = web.Application(client_max_size=20 * 1024 * 1024)

    app.router.add_static('/static', path=str(STATIC_DIR), show_index=True)
    app.router.add_post('/api/generate', handle_upload)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, 'localhost', 8080)
    await site.start()
    print("HTTP Server started on http://localhost:8080")
    return runner

async def main():
    # Запускаем aiohttp сервер (веб-приложение)
    runner = await init_webapp()

    try:
        # Запускаем бота (polling)
        print("Bot is starting...")
        await dp.start_polling(bot)
    finally:
        # Корректно останавливаем сервер при выходе
        await runner.cleanup()



if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Бот остановлен.")