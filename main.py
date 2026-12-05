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
    # Используем глобальную переменную WEBAPP_URL
    web_app_info = WebAppInfo(url=WEBAPP_URL)
    
    button = InlineKeyboardButton(
        text="✨ Открыть Генератор Тем",
        web_app=web_app_info
    )
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[button]])
    
    await message.answer(
        "Привет! Я могу помочь тебе найти идеи для Instagram.\nНажми кнопку ниже:",
        reply_markup=keyboard
    )

async def handle_upload(request):
    try:
        # 1. Получаем данные формы
        data = await request.post()
        
        if 'photo' not in data:
            return web.json_response({"success": False, "error": "Фото не получено"}, status=400)
        
        photo_file = data['photo']
        num_ideas_str = data.get('num_ideas', '5')
        
        try:
            num_ideas = int(num_ideas_str)
        except ValueError:
            num_ideas = 5
            
        # 2. Читаем фото в base64
        image_bytes = await photo_file.read()
        if len(image_bytes) == 0:
             return web.json_response({"success": False, "error": "Пустой файл"}, status=400)
             
        base64_image = base64.b64encode(image_bytes).decode('utf-8')
        
        # 3. Формируем промпт для Groq/Qwen
        prompt_text = f"Предложи {num_ideas} креативных идей для постов в Instagram на основе этого фото. Каждая идея должна быть отдельным абзацем текста."
        
        messages = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt_text},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{base64_image}"
                        }
                    }
                ]
            }
        ]
        
        # 4. Вызов API
        response = await client.chat.completions.create(
            model="qwen/qwen3.8-27b", # Или твоя модель
            messages=messages,
            max_tokens=1024,
            temperature=0.7
        )
        
        ai_text = response.choices[0].message.content
        
        # 5. Парсим идеи (разбиваем по двойным переводам строк или нумерации)
        # Простой парсер: делим по "\n\n" или "." если текст сплошной
        ideas_list = []
        lines = ai_text.split('\n')
        current_idea = ""
        
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            # Если строка начинается с цифры или маркера списка — это новая идея
            if stripped.startswith(('1.', '2.', '3.', '-', '*', '#')) or (len(stripped) < 5 and stripped.isdigit()):
                if current_idea:
                    ideas_list.append(current_idea.strip())
                current_idea = stripped
            else:
                current_idea += " " + stripped
                
        if current_idea:
            ideas_list.append(current_idea.strip())
            
        # Если парсер не сработал (слишком сложный текст), просто возвращаем весь текст как одну идею
        if not ideas_list:
            ideas_list = [ai_text]
            
        # Обрезаем до нужного количества
        final_ideas = ideas_list[:num_ideas]
        
        # 6. Возвращаем успешный ответ
        return web.json_response({
            "success": True,
            "ideas": final_ideas
        })
        
    except Exception as e:
        logger.error(f"Ошибка генерации: {str(e)}")
        # Важно: возвращаем понятную ошибку для фронта
        return web.json_response({
            "success": False,
            "error": str(e)
        }, status=500)

async def init_webapp():
    app = web.Application(client_max_size=20 * 1024 * 1024)
    
    # 1. Проверяем, существует ли папка static
    if not STATIC_DIR.exists():
        print(f"⚠️ ОШИБКА: Папка {STATIC_DIR} не найдена! Создаём её...")
        STATIC_DIR.mkdir(parents=True, exist_ok=True)
        
        # Создаем заглушку index.html, чтобы сервер не падал
        with open(STATIC_DIR / "index.html", "w", encoding="utf-8") as f:
            f.write("<h1>Static folder created. Please upload your files.</h1>")

    # 2. Раздаем статику из папки /static
    app.router.add_static('/static', path=str(STATIC_DIR), show_index=True)
    
    # 3. ВАЖНО: Обработка корневого запроса (/)
    # Telegram иногда стучится именно сюда при открытии WebView
    async def handle_root(request):
        return web.FileResponse(STATIC_DIR / "index.html")
    
    app.router.add_get('/', handle_root)
    
    # 4. Твой API для генерации идей
    app.router.add_post('/api/generate', handle_upload)
    
    runner = web.AppRunner(app)
    await runner.setup()
    
    # Bind to 0.0.0.0 and PORT for Render compatibility
    port = int(os.getenv("PORT", 10000))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    
    print(f"✅ HTTP Server started on 0.0.0.0:{port}")
    print(f"📂 Serving static from: {STATIC_DIR}")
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