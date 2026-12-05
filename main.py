import re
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

import re # Добавляем регулярные выражения для очистки текста
import base64
import logging
from aiohttp import web

# Предполагается, что client (AsyncOpenAI) уже создан глобально выше

async def handle_upload(request):
    try:
        data = await request.post()
        
        if 'photo' not in data:
            return web.json_response({"success": False, "error": "Поле 'photo' отсутствует"}, status=400)
        
        photo_field = data['photo']
        num_ideas_str = data.get('num_ideas', '5')
        
        try:
            num_ideas = int(num_ideas_str)
        except ValueError:
            num_ideas = 5
            
        # Читаем байты из временного файла корректно
        if hasattr(photo_field, 'file'):
            image_bytes = photo_field.file.read() 
        else:
            image_bytes = photo_field.value
            
        if not image_bytes or len(image_bytes) == 0:
            return web.json_response({"success": False, "error": "Файл пустой"}, status=400)
            
        # Конвертируем в base64
        base64_image = base64.b64encode(image_bytes).decode('utf-8')
        
        # ИСПРАВЛЕНИЕ 1: Жесткий промпт. Требуем только сами темы, без приветствий и советов.
        prompt_text = f"""
Ты профессиональный SMM-менеджер. Проанализируй прикреплённое фото и предложи РОВНО {num_ideas} креативных концепций (тем) для постов в Instagram.

СТРОГИЕ ПРАВИЛА ОТВЕТА:
1. Выдавай ТОЛЬКО сами тексты идей/концепций. Никаких вступлений ("Вот ваши идеи"), заключений или пояснений.
2. Каждая идея должна быть отдельным смысловым блоком (описание визуала + мысль поста).
3. Не давай технических советов (например, "сделайте вот такое фото"). Давай именно КОНЦЕПЦИИ готовых постов.
4. Разделяй каждую новую идею пустой строкой (\n\n).
5. НЕ используй нумерацию списков (1., 2., - ), пиши сплошным текстом для каждой идеи.
"""
        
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
        
        response = await client.chat.completions.create(
            model="qwen/qwen3.8-27b",
            messages=messages,
            max_tokens=800, # Безопасный лимит для free tier
            temperature=0.7
        )
        
        raw_ai_text = response.choices[0].message.content
        
        # ИСПРАВЛЕНИЕ 2: Умный парсер текста
        ideas_list = parse_clean_ideas(raw_ai_text, num_ideas)
        
        if not ideas_list:
            # Если парсер вообще ничего не нашел (крайний случай), отдаем весь текст одной идеей
            ideas_list = [raw_ai_text.strip()] 
            
        return web.json_response({
            "success": True,
            "ideas": ideas_list
        })

    except Exception as e:
        logging.error(f"Ошибка генерации: {str(e)}")
        return web.json_response({
            "success": False,
            "error": str(e)
        }, status=500)


def parse_clean_ideas(text, target_count):
    """Разбивает текст AI на чистые идеи, удаляя мусор."""
    
    # 1. Режем текст по двойным переводам строк
    blocks = text.split('\n\n')
    clean_ideas = []
    
    for block in blocks:
        block = block.strip()
        
        # Отсекаем явный мусор
        if not block:
            continue
        if block.startswith('---') or block.startswith('___'):
            continue
        if len(block) < 10: # Слишком короткие обрывки
            continue
            
        # Удаляем возможную нумерацию в начале (если модель нарушила правила)
        # Регулярка ищет цифры/маркеры списка в самом начале блока
        cleaned_block = re.sub(r'^[\d\-•]+\.\s*', '', block)
        cleaned_block = re.sub(r'^[\*\#\-\_\=\~]+$', '', cleaned_block) # Удаляем блоки из одних символов
        
        # Удаляем Markdown жирности (**текст**), если он мешает чтению
        cleaned_block = cleaned_block.replace('**', '')
        
        if cleaned_block and len(cleaned_block) > 10:
            clean_ideas.append(cleaned_block)
            
    # 2. Ограничиваем результат нужным количеством
    return clean_ideas[:target_count]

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