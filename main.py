import re
import base64
import logging
from aiohttp import web

async def handle_upload(request):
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
        
        logging.info(f"Processing {len(image_contents)} photos | Mode: {mode} | Items: {num_items}")
        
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
        
        response = await client.chat.completions.create(
            model="qwen/qwen3.8-27b",
            messages=messages,
            max_tokens=800,
            temperature=0.7
        )
        
        raw_text = response.choices[0].message.content.strip()
        logging.info(f"AI raw response length: {len(raw_text)} chars")
        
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
        logging.error(f"Generation error: {str(e)}", exc_info=True)
        return web.json_response({
            "success": False,
            "error": str(e)
        }, status=500)


def parse_tags(text, target_count):
    """Extract hashtags from AI response."""
    # Find all #word patterns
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