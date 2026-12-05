import os
import sys
import asyncio
import logging
import base64
import re
from pathlib import Path

# Импорты Aiogram
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

# Импорты Aiohttp
from aiohttp import web

# Импорты OpenAI SDK (Groq API)
from openai import AsyncOpenAI

# Настройка логирования
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Пути проекта
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

# Глобальные ссылки (инициализируются в main)
bot_instance = None
dispatcher_instance = None
groq_client = None

WEBAPP_URL = os.getenv("WEB_APP_URL", "https://yanabloger-bot.onrender.com/static/index.html")

# ==============================================================================
# WEB SERVER HANDLERS
# ==============================================================================

async def handle_upload(request):
    """Обрабатывает POST-запросы с фото для генерации идей или тегов."""
    try:
        data = await request.post()
        
        mode = data.get('mode', 'ideas')          
        num_items_str = data.get('num_items', '5')
        photo_count_str = data.get('photo_count', '1')
        
        try:
            num_items = int(num_items_str)
        except ValueError:
            num_items = 5
            
        try:
            photo_count = min(int(photo_count_str), 7)  
        except ValueError:
            photo_count = 1
        
        image_contents = []
        for i in range(photo_count):
            field_name = f'photo_{i}'
            if field_name not in data:
                continue
                
            photo_field = data[field_name]
            
            # Чтение байтов из FileField
            if hasattr(photo_field, 'file'):
                image_bytes = photo_field.file.read()
            elif hasattr(photo_field, 'value'):
                image_bytes = photo_field.value
            else:
                continue
                
            if not image_bytes or len(image_bytes) == 0:
                continue
                
            b64 = base64.b64encode(image_bytes).decode('utf-8')
            image_contents.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"}
            })
        
        if not image_contents:
            return web.json_response({"success": False, "error": "Ни одного фото не получено"}, status=400)
        
        logger.info(f"Processing {len(image_contents)} photos | Mode: {mode}")
        
        # Промпт
        if mode == 'tags':
            prompt_text = f"""Проанализируй прикреплённые фотографии ({len(image_contents)} шт.) и подбери РОВНО {num_items} релевантных хештегов для Instagram.
ПРАВИЛА:
1. Верни ТОЛЬКО список хештегов через пробел. Без нумерации.
2. Каждый тег начинай с символа #.
3. Никакого другого текста кроме самих тегов."""
        else:
            prompt_text = f"""Ты профессиональный SMM-менеджер. Проанализируй прикреплённые фотографии ({len(image_contents)} шт.) и предложи РОВНО {num_items} креативных концепций для постов в Instagram.
СТРОГИЕ ПРАВИЛА:
1. Выдавай ТОЛЬКО тексты концепций. Без вступлений.
2. Каждая концепция = описание визуала + мысль поста.
3. Разделяй каждую концепцию пустой строкой (\n\n).
4. НЕ нумеруй списки."""
        
        user_content = [{"type": "text", "text": prompt_text}] + image_contents
        messages = [{"role": "user", "content": user_content}]
        
        # Вызов Groq API
        response = await groq_client.chat.completions.create(
            model="qwen/qwen3.8-27b", 
            messages=messages,
            max_tokens=800, 
            temperature=0.7
        )
        
        raw_text = response.choices[0].message.content.strip()
        
        # Парсинг
        if mode == 'tags':
            results = parse_tags(raw_text, num_items)
        else:
            results = parse_ideas(raw_text, num_items)
        
        if not results:
            results = ["Не удалось обработать ответ."]
        
        return web.json_response({"success": True, "mode": mode, "results": results})

    except Exception as e:
        logger.error(f"Generation error: {str(e)}", exc_info=True)
        return web.json_response({"success": False, "error": str(e)}, status=500)


def parse_tags(text, target_count):
    tags = re.findall(r'#[\wа-яА-ЯёЁ]+', text, re.UNICODE)
    seen = set()
    unique_tags = []
    for tag in tags:
        lower_tag = tag.lower()
        if lower_tag not in seen:
            seen.add(lower_tag)
            unique_tags.append(tag)
    return unique_tags[:target_count]


def parse_ideas(text, target_count):
    blocks = text.split('\n\n')
    clean_ideas = []
    for block in blocks:
        block = block.strip()
        if not block or len(block) < 15:
            continue
        if re.match(r'^[-_=*~#]{3,}$', block):
            continue
        cleaned = re.sub(r'^[\d\-•]+\.\s*', '', block)
        cleaned = cleaned.replace('**', '').replace('*', '')
        cleaned = cleaned.strip()
        if cleaned and len(cleaned) >= 15:
            clean_ideas.append(cleaned)
    return clean_ideas[:target_count]


async def init_webapp():
    app = web.Application(client_max_size=20 * 1024 * 1024)
    
    app.router.add_static('/static', path=str(STATIC_DIR), show_index=False)
    
    async def handle_root(request):
        return web.FileResponse(STATIC_DIR / "index.html")
    app.router.add_get('/', handle_root)
    
    app.router.add_post('/api/generate', handle_upload)
    
    runner = web.AppRunner(app)
    await runner.setup()
    
    port = int(os.getenv("PORT", 10000))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    
    logger.info(f"✅ HTTP Server started on 0.0.0.0:{port}")
    return runner

# ==============================================================================
# TELEGRAM BOT HANDLER (Registered inside main to avoid NameError)
# ==============================================================================

async def cmd_start(message: types.Message):
    global dispatcher_instance
    # Создаем кнопку Mini App
    web_app_info = WebAppInfo(url=WEBAPP_URL)
    button = InlineKeyboardButton(text="✨ Открыть Генератор Тем", web_app=web_app_info)
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[button]])
    
    await message.answer(
        "Привет! Я могу помочь тебе найти идеи для Instagram.\nНажми кнопку ниже:",
        reply_markup=keyboard
    )

# ==============================================================================
# MAIN ENTRY POINT
# ==============================================================================

async def main():
    global bot_instance, dispatcher_instance, groq_client
    
    # 1. Проверка ключей
    api_key = os.getenv("GROQ_API_KEY")
    token = os.getenv("BOT_TOKEN")
    
    if not api_key:
        raise ValueError("❌ GROQ_API_KEY not found!")
    if not token:
        raise ValueError("❌ BOT_TOKEN not found!")
        
    # 2. Инициализация клиентов
    groq_client = AsyncOpenAI(api_key=api_key, base_url="https://api.groq.com/openai/v1")
    bot_instance = Bot(token=token)
    dispatcher_instance = Dispatcher()
    
    # 3. Регистрация хэндлера ТЕПЕРЬ, когда dp существует
    dispatcher_instance.message.register(cmd_start, CommandStart())
    
    # 4. Запуск веб-сервера
    runner = await init_webapp()
    
    try:
        logger.info("🚀 Starting polling...")
        await dispatcher_instance.start_polling(bot_instance)
    finally:
        await runner.cleanup()
        await bot_instance.session.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as e:
        logger.error(f"FATAL ERROR: {e}", exc_info=True)
        sys.exit(1)