import os
import sys
import asyncio
import logging
import base64
import re
from pathlib import Path

# Импорты Aiogram (Telegram Bot)
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

# Импорты Aiohttp (Web Server)
from aiohttp import web

# Импорты OpenAI SDK (Groq API)
from openai import AsyncOpenAI

# Настройка логирования
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Пути проекта
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

# Глобальные переменные
bot = None
dp = None
client = None # Клиент Groq
WEBAPP_URL = os.getenv("WEB_APP_URL", "https://yanabloger-bot.onrender.com/static/index.html")

# ==============================================================================
# WEB SERVER HANDLERS (Mini App Backend)
# ==============================================================================

async def handle_upload(request):
    """Обрабатывает POST-запросы с фото (до 7 шт.) для генерации идей или тегов."""
    try:
        data = await request.post()
        
        mode = data.get('mode', 'ideas')          # 'ideas' или 'tags'
        num_items_str = data.get('num_items', '5')
        photo_count_str = data.get('photo_count', '1')
        
        try:
            num_items = int(num_items_str)
        except ValueError:
            num_items = 5
            
        try:
            photo_count = min(int(photo_count_str), 7)  # Hard cap at 7
        except ValueError:
            photo_count = 1
        
        # Collect all uploaded images as base64
        image_contents = []
        for i in range(photo_count):
            field_name = f'photo_{i}'
            if field_name not in data:
                continue
                
            photo_field = data[field_name]
            
            # Reading bytes from FileField correctly for aiohttp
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
        
        logger.info(f"Processing {len(image_contents)} photos | Mode: {mode} | Items: {num_items}")
        
        # Build prompt based on mode
        if mode == 'tags':
            prompt_text = f"""Проанализируй прикреплённые фотографии ({len(image_contents)} шт.) и подбери РОВНО {num_items} релевантных хештегов для Instagram.

ПРАВИЛА:
1. Верни ТОЛЬКО список хештегов через пробел. Без нумерации, без пояснений.
2. Каждый тег начинай с символа #.
3. Смешивай популярные (#love, #instagood) и нишевые теги.
4. Учитывай содержание фото: объекты, настроение, стиль, локацию.
5. Никакого другого текста кроме самих тегов."""
        else:
            prompt_text = f"""Ты профессиональный SMM-менеджер. Проанализируй прикреплённые фотографии ({len(image_contents)} шт.) и предложи РОВНО {num_items} креативных концепций для постов в Instagram.

СТРОГИЕ ПРАВИЛА:
1. Выдавай ТОЛЬКО тексты концепций. Без вступлений, заключений, приветствий.
2. Каждая концепция = описание визуала + основная мысль поста + эмоциональный крючок.
3. Не давай технических советов по съёмке. Давай готовые КОНЦЕПЦИИ.
4. Разделяй каждую концепцию пустой строкой (\n\n).
5. НЕ нумеруй списки. Пиши сплошным текстом.
6. Если фото несколько — учитывай их как единую серию/карусель."""
        
        # Construct messages array with ALL images
        user_content = [{"type": "text", "text": prompt_text}] + image_contents
        
        messages = [
            {"role": "user", "content": user_content}
        ]
        
        # Call Groq API
        response = await client.chat.completions.create(
            model="qwen/qwen3.8-27b", # Актуальная Vision-модель
            messages=messages,
            max_tokens=800, # Безопасный лимит для free tier (<1000 OTPM)
            temperature=0.7
        )
        
        raw_text = response.choices[0].message.content.strip()
        logger.info(f"AI raw response length: {len(raw_text)} chars")
        
        # Parse based on mode
        if mode == 'tags':
            results = parse_tags(raw_text, num_items)
        else:
            results = parse_ideas(raw_text, num_items)
        
        if not results:
            results = ["Не удалось обработать ответ. Попробуйте другое фото."]
        
        return web.json_response({
            "success": True,
            "mode": mode,
            "results": results
        })

    except Exception as e:
        logger.error(f"Generation error: {str(e)}", exc_info=True)
        return web.json_response({
            "success": False,
            "error": str(e)
        }, status=500)


def parse_tags(text, target_count):
    """Extract hashtags from AI response."""
    # Find all #word patterns (supports Cyrillic too)
    tags = re.findall(r'#[\wа-яА-ЯёЁ]+', text, re.UNICODE)
    
    # Deduplicate while preserving order
    seen = set()
    unique_tags = []
    for tag in tags:
        lower_tag = tag.lower()
        if lower_tag not in seen:
            seen.add(lower_tag)
            unique_tags.append(tag)
    
    return unique_tags[:target_count]


def parse_ideas(text, target_count):
    """Split AI response into clean idea blocks."""
    # Split by double newline
    blocks = text.split('\n\n')
    clean_ideas = []
    
    for block in blocks:
        block = block.strip()
        
        # Skip empty/tiny/junk blocks
        if not block or len(block) < 15:
            continue
        if re.match(r'^[-_=*~#]{3,}$', block):
            continue
            
        # Remove leading numbering/markdown artifacts
        cleaned = re.sub(r'^[\d\-•]+\.\s*', '', block)
        cleaned = cleaned.replace('**', '').replace('*', '')
        cleaned = cleaned.strip()
        
        if cleaned and len(cleaned) >= 15:
            clean_ideas.append(cleaned)
    
    return clean_ideas[:target_count]


async def init_webapp():
    """Initializes the aiohttp web server."""
    app = web.Application(client_max_size=20 * 1024 * 1024) # 20MB limit
    
    # Serve static files (index.html etc.)
    app.router.add_static('/static', path=str(STATIC_DIR), show_index=False)
    
    # Root handler to serve index.html directly
    async def handle_root(request):
        return web.FileResponse(STATIC_DIR / "index.html")
    app.router.add_get('/', handle_root)
    
    # API endpoint for generation
    app.router.add_post('/api/generate', handle_upload)
    
    runner = web.AppRunner(app)
    await runner.setup()
    
    # CRITICAL FOR RENDER: Bind to 0.0.0.0 and PORT env var
    port = int(os.getenv("PORT", 10000))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    
    logger.info(f"✅ HTTP Server started on 0.0.0.0:{port}")
    return runner

# ==============================================================================
# TELEGRAM BOT HANDLERS
# ==============================================================================

@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    """Handles /start command."""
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

# ==============================================================================
# MAIN ENTRY POINT
# ==============================================================================

async def main():
    global bot, dp, client
    
    # 1. Initialize Groq Client
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY not found in environment variables!")
    
    client = AsyncOpenAI(
        api_key=api_key,
        base_url="https://api.groq.com/openai/v1"
    )
    
    # 2. Initialize Bot
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise ValueError("BOT_TOKEN not found in environment variables!")
        
    bot = Bot(token=token)
    dp = Dispatcher()
    
    # Register handlers
    dp.message.register(cmd_start, CommandStart())
    
    # 3. Start Web Server parallel to Bot Polling
    runner = await init_webapp()
    
    try:
        logger.info("Starting polling...")
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()
        await bot.session.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass