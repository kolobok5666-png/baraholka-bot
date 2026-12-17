"""Барахолка v3 — увесь бот в ОДНОМУ файлі bot.py.

Що вміє:
- головне меню в приватному чаті;
- створення оголошення покроково (категорія → підкатегорія → фото →
  назва → опис → ціна → місто → доставка → контакт → перегляд);
- публікація оголошення в потрібну гілку групи;
- кнопки категорій будуються з реальних гілок (без «Правил» і чату);
- видалення прямих повідомлень користувачів у тематичних гілках;
- тиха кнопка-підказка в гілці (не частіше ніж раз на 2 хвилини);
- чернетки, користувачі, оголошення — у SQLite (не в пам'яті);
- тестовий режим, команди /scan, /map, /unmap, /topics, /version, /chatid.

Запуск на Railway: python3 bot.py (див. Procfile).
"""

import asyncio
import json
import logging
import os
import re
import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from html import escape

import aiosqlite
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Message,
)
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("baraholka")


# ===========================================================================
# 1. НАЛАШТУВАННЯ
# ===========================================================================

# Токен бота від @BotFather. На Railway змінна має називатися TOKEN.
BOT_TOKEN = (os.getenv("TOKEN") or os.getenv("BOT_TOKEN") or "").strip()

# Telegram ID адміністратора.
HARDCODED_ADMIN_ID = 461432212

try:
    ADMIN_ID = int(os.getenv("ADMIN_ID", "0") or 0)
except ValueError:
    ADMIN_ID = 0
if not ADMIN_ID:
    ADMIN_ID = HARDCODED_ADMIN_ID

# ID групи: число -100... або @username.
# Для основної групи краще задати GROUP_CHAT_ID у Railway (Variables).
# Якщо хочете вписати прямо в код — вставте ID між лапками, напр. "-1001234567890".
HARDCODED_GROUP_CHAT_ID = "-1004313637459"  # основна група

_group_raw = (
    os.getenv("GROUP_CHAT_ID")
    or os.getenv("GROUP_CHAT")
    or HARDCODED_GROUP_CHAT_ID
    or ""
).strip()
if _group_raw.lstrip("-").isdigit():
    GROUP_CHAT_ID = int(_group_raw)
else:
    GROUP_CHAT_ID = _group_raw  # @username або порожньо

# Відомі гілки: thread_id -> ключ категорії.
# "правила/спілкування" (та подібні) — службові гілки, бот їх не модерує/не закриває.
# ОСНОВНА ГРУПА (маршрут як у старому боті):
HARDCODED_TOPICS: dict[int, str] = {
    25: "техніка",
    26: "авто",
    27: "одяг",
    28: "дім",
    29: "інструменти",
    30: "ігри",
    31: "хобі",
    32: "інше",
    7: "спорт",
    6: "обмін",
    4: "куплю",
    5: "аукціон",
    # Правила/Спілкування — службові гілки, не закриваємо.
}

# SQLite. На Railway з Volume база автоматично ляже в /data.
_default_db = "/data/baraholka.db" if os.path.isdir("/data") else "baraholka.db"
DB_PATH = os.getenv("DB_PATH") or _default_db

# Скільки секунд не повторювати кнопку-підказку в одній гілці.
PROMPT_COOLDOWN = int(os.getenv("PROMPT_COOLDOWN", "120") or 120)

MAX_PHOTOS = int(os.getenv("MAX_PHOTOS", "10") or 10)
AD_TTL_DAYS = int(os.getenv("AD_TTL_DAYS", "30") or 30)
# Максимум оголошень від одного користувача в одній гілці за добу.
MAX_ADS_PER_THREAD_PER_DAY = int(os.getenv("MAX_ADS_PER_THREAD_PER_DAY", "5") or 5)
PUBLISH_COOLDOWN_SECONDS = int(os.getenv("PUBLISH_COOLDOWN_SECONDS", "60") or 60)

# Тестовий режим: адмін також бачить підказку, щоб перевіряти механізми.
TEST_MODE = os.getenv("TEST_MODE", "1") == "1"

CODE_VERSION = "v3-main-4"


# ===========================================================================
# 2. КАТЕГОРІЇ
# ===========================================================================

CATEGORIES = [
    {"key": "техніка", "title": "📱 Техніка", "subs": ["Телефони", "Ноутбуки/ПК", "Побутова техніка", "ТВ/аудіо", "Гаджети/аксесуари", "Інше"]},
    {"key": "авто", "title": "🚗 Авто", "subs": ["Авто/мото", "Запчастини", "Шини/диски", "Аксесуари", "Інше"]},
    {"key": "одяг", "title": "👕 Одяг", "subs": ["Жіночий", "Чоловічий", "Дитячий", "Взуття", "Аксесуари", "Інше"]},
    {"key": "дім", "title": "🏠 Дім", "subs": ["Меблі", "Посуд/кухня", "Декор", "Освітлення", "Ремонт/сад", "Інше"]},
    {"key": "інструменти", "title": "🔧 Інструменти", "subs": ["Електроінструмент", "Ручний інструмент", "Генератори/компресори", "Інше"]},
    {"key": "ігри", "title": "🎮 Ігри", "subs": ["Приставки", "Відеоігри", "Аксесуари", "Настільні ігри", "Інше"]},
    {"key": "спорт", "title": "🚲 Спорт", "subs": ["Велосипеди/самокати", "Спортінвентар", "Туризм/кемпінг", "Риболовля", "Інше"]},
    {"key": "хобі", "title": "🎨 Хобі", "subs": ["Книги", "Музика/вініл", "Колекції/антикваріат", "Інше"]},
    {"key": "обмін", "title": "🔄 Обмін", "subs": ["Обмін"]},
    {"key": "куплю", "title": "🔎 Куплю / шукаю", "subs": ["Куплю"]},
    {"key": "інше", "title": "📦 Інше", "subs": ["Інше"]},
    {"key": "аукціон", "title": "🔨 Аукціон", "subs": ["Лот"]},
]

CATEGORY_TITLE = {c["key"]: c["title"] for c in CATEGORIES}

# Гілки, у яких бот не працює і не видаляє повідомлення.
IGNORED_TOPIC_WORDS = (
    "правила", "спілкування", "загальне", "флуд", "offtop", "general", "чат",
)

# Ключові слова для автовизначення категорії за назвою теми.
TOPIC_KEYWORDS = {
    "техніка": ("техніка", "техника", "електрон"),
    "авто": ("авто", "автомоб", "машин"),
    "одяг": ("одяг", "одеж", "взутт"),
    "дім": ("дім", "дом", "побут"),
    "інструменти": ("інструмент", "инструмент"),
    "ігри": ("ігри", "игры", "консол"),
    "спорт": ("спорт", "велосип"),
    "хобі": ("хобі", "хобби", "колекц"),
    "обмін": ("обмін", "обмен"),
    "куплю": ("куплю", "шукаю", "ищу"),
    "аукціон": ("аукціон", "аукцион", "лот", "торг"),
    "інше": ("інше", "прочее", "різне"),
}


def detect_category(topic_name: str):
    """Повертає ключ категорії за назвою гілки або None."""
    if not topic_name:
        return None
    low = " ".join(topic_name.lower().split())
    for word in IGNORED_TOPIC_WORDS:
        if word in low:
            return None
    for key, words in TOPIC_KEYWORDS.items():
        if any(word in low for word in words):
            return key
    return None


def category_from_text(text: str):
    """Ключ категорії з короткого тексту (ключ, назва або ключове слово)."""
    if not text:
        return None
    low = " ".join(text.lower().split())
    for key, title in CATEGORY_TITLE.items():
        if low == key or low == title.lower():
            return key
    return detect_category(text)


def _exact_category(text: str):
    """Категорія лише за точним збігом («техніка», «📱 Техніка»).

    Потрібно, щоб адміністратор випадково не переприв'язав гілку
    звичайною фразою на кшталт «продам техніку».
    """
    low = " ".join((text or "").lower().split())
    if not low:
        return None
    for key, title in CATEGORY_TITLE.items():
        if low == key or low == title.lower():
            return key
    return None


def subcategories(category_key: str):
    for cat in CATEGORIES:
        if cat["key"] == category_key:
            return cat["subs"]
    return []


def is_ignored_topic(name: str) -> bool:
    """True, якщо гілка службова (правила, загальний чат тощо)."""
    low = " ".join((name or "").lower().split())
    return any(word in low for word in IGNORED_TOPIC_WORDS)


def available_categories(topic_map=None):
    """Категорії для меню створення оголошення.

    Показує всі відомі категорії (крім службових), щоб можна було
    створити оголошення навіть якщо гілку ще не прив'язали вручну.
    """
    ignored = {"правила", "спілкування", "чат", "загальне", "general"}
    result = []
    seen = set()
    for cat in CATEGORIES:
        key = (cat.get("key") or "").strip().lower()
        if not key or key in ignored or key in seen:
            continue
        seen.add(key)
        result.append(cat)

    # Додаємо також категорії з мапи (якщо є нестандартні).
    if topic_map is None:
        topic_map = HARDCODED_TOPICS
    for raw in (topic_map or {}).values():
        key = (raw or "").strip().lower()
        if not key or key in ignored or key in seen:
            continue
        seen.add(key)
        result.append({"key": key, "title": key.capitalize(), "subs": []})
    return result


def _cat_label(key) -> str:
    if not key:
        return "—"
    return CATEGORY_TITLE.get(key, str(key))


# ===========================================================================
# 3. ТЕКСТИ
# ===========================================================================

def money(value: int) -> str:
    return f"{int(value):,}".replace(",", " ")


def price_text(kind: str | None, value: int | None) -> str:
    if kind == "free":
        return "Безкоштовно"
    if kind == "deal":
        return "Договірна"
    if kind == "fixed" and value:
        return f"{money(value)} грн"
    return "Договірна"


def _parse_dt(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _fmt_dt(value) -> str:
    dt = _parse_dt(value)
    return dt.strftime("%d.%m.%Y %H:%M") if dt else "—"


def _days_left(value) -> int | None:
    dt = _parse_dt(value)
    if not dt:
        return None
    return max(0, (dt - datetime.now()).days)


def seller_text(contact_mode: str | None, username: str | None,
                full_name: str | None) -> str:
    if contact_mode == "username" and username:
        return f"@{username}"
    if contact_mode == "username" and full_name:
        return escape(full_name)
    return "через бота (контакт приховано)"


def _fmt_left(value) -> str:
    dt = _parse_dt(value)
    if not dt:
        return ""
    delta = dt - datetime.now()
    secs = int(delta.total_seconds())
    if secs <= 0:
        return "завершено"
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    mins, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} д.")
    if hours:
        parts.append(f"{hours} год.")
    if not days and mins:
        parts.append(f"{mins} хв.")
    return " ".join(parts) or "менше хвилини"


def build_ad_text(data: dict) -> str:
    """Повний текст оголошення у єдиному шаблоні."""
    title = escape(data.get("title") or "")
    description = escape(data.get("description") or "")
    city = escape(data.get("city") or "")
    delivery_raw = data.get("delivery")
    if isinstance(delivery_raw, str):
        delivery_items = [p.strip() for p in delivery_raw.split(",") if p.strip()]
    else:
        delivery_items = list(delivery_raw or [])
    delivery = escape(", ".join(delivery_items) or "За домовленістю")
    seller = seller_text(
        data.get("contact_mode"), data.get("contact_username"), data.get("full_name")
    )
    is_auction = str(data.get("category_key") or "") == "аукціон" or bool(data.get("auction"))

    if is_auction:
        start_price = data.get("start_price") or data.get("price_value") or 0
        current_bid = data.get("current_bid")
        bid_step = data.get("bid_step") or 0
        bid_count = int(data.get("bid_count") or 0)
        end_at = data.get("auction_end_at")
        lines = ["🔨 <b>АУКЦІОН</b>", "", f"<b>{title}</b>"]
        if description:
            lines += ["", "📝 <b>Опис:</b>", description]
        lines += [
            "",
            f"💰 <b>Стартова ціна:</b> {money(int(start_price))} грн",
            f"📈 <b>Поточна ставка:</b> {(money(int(current_bid)) + ' грн') if current_bid else 'ще немає'}",
            f"➕ <b>Крок ставки:</b> {money(int(bid_step))} грн",
            f"👥 <b>Ставок:</b> {bid_count}",
            f"⏳ <b>Завершення:</b> {_fmt_dt(end_at)}" + (f" (лишилось {_fmt_left(end_at)})" if _fmt_left(end_at) and _fmt_left(end_at) != 'завершено' else ""),
            f"📍 <b>Місто:</b> {city}",
            f"🚚 <b>Доставка:</b> {delivery}",
            "",
            f"👤 <b>Продавець:</b> {seller}",
            "",
            "Щоб зробити ставку — натисніть кнопку під оголошенням.",
        ]
        return "\n".join(lines)

    price = price_text(data.get("price_kind"), data.get("price_value"))
    lines = ["🟢 <b>ПРОДАЖ</b>", "", f"<b>{title}</b>"]
    if description:
        lines += ["", "📝 <b>Опис:</b>", description]
    lines += [
        "",
        f"💰 <b>Ціна:</b> {price}",
        f"📍 <b>Місто:</b> {city}",
        f"🚚 <b>Доставка:</b> {delivery}",
        "",
        f"👤 <b>Продавець:</b> {seller}",
    ]
    return "\n".join(lines)


def build_short_caption(data: dict) -> str:
    """Короткий підпис до альбому, якщо повний текст > 1024 символів."""
    title = escape(data.get("title") or "")
    price = price_text(data.get("price_kind"), data.get("price_value"))
    city = escape(data.get("city") or "")
    return f"🟢 <b>ПРОДАЖ</b>\n\n<b>{title}</b>\n💰 {price}\n📍 {city}"


def preview_text(data: dict) -> str:
    cat = CATEGORY_TITLE.get(data.get("category_key"), data.get("category_key") or "")
    sub = data.get("subcategory") or "—"
    photos = len(data.get("photos") or [])
    return (
        "👀 <b>Попередній перегляд</b>\n\n"
        f"Категорія: {cat}\n"
        f"Підкатегорія: {escape(sub)}\n"
        f"Фото: {photos}\n\n"
        "──────────────\n\n" + build_ad_text(data)
    )


RULES_TEXT = (
    "ℹ️ <b>Правила та допомога</b>\n\n"
    "<b>Як створити оголошення</b>\n"
    "1. Натисніть «➕ Створити оголошення» (у боті або під постом у групі).\n"
    "2. Оберіть категорію та заповніть кроки.\n"
    "3. Можна написати одним повідомленням, напр.: "
    "«Телевізор 2000 грн Львів хороший стан» — бот сам підхопить ціну/місто.\n"
    "4. Фото — до 10 шт. (можна пропустити).\n"
    "5. Перевірте перегляд і натисніть «Опублікувати».\n\n"
    "<b>Як редагувати або видалити</b>\n"
    "• Відкрийте «📦 Мої оголошення» у боті.\n"
    "• «✏️» — редагувати, «🗑» — видалити (видалиться і з групи).\n"
    "• «🔨 Мої аукціони» — ваші лоти аукціону.\n\n"
    "<b>Аукціон</b>\n"
    "• Оберіть категорію «Аукціон», вкажіть стартову ціну, крок ставки і тривалість.\n"
    "• Учасники ставлять ставки кнопкою під оголошенням.\n\n"
    "<b>Правила</b>\n"
    "• Оголошення публікуються через бота.\n"
    "• Заборонені шахрайство, зброя, наркотики, фейки, спам та інші незаконні товари/послуги.\n"
    "• Оголошення активне 30 днів.\n"
    "• Адміністрація може видалити оголошення, що порушує правила.\n\n"
    "Якщо щось не працює — напишіть адміністратору групи."
)

WELCOME_TEXT = (
    "👋 Вітаю в <b>Барахолка України</b>!\n\n"
    "Оберіть, що хочете зробити:\n"
    "➕ <b>Створити оголошення</b> — розмістити товар\n"
    "📦 <b>Мої оголошення</b> — переглянути або видалити\n"
    "🔎 <b>Пошук товарів</b> — знайти потрібне\n"
    "❤️ <b>Обране</b> — збережені оголошення\n"
    "🔔 <b>Сповіщення</b> — нові товари в категоріях\n"
    "ℹ️ <b>Правила та допомога</b>"
)

NOTIFY_TEXT = (
    "🔔 <b>Сповіщення про нові оголошення</b>\n\n"
    "Натисніть на категорію, щоб увімкнути або вимкнути її.\n"
    "✅ — увімкнено, ⬜ — вимкнено.\n\n"
    "Коли в обраній категорії з'явиться нове оголошення, "
    "бот надішле вам повідомлення."
)




# ===========================================================================
# 4. КЛАВІАТУРИ
# ===========================================================================

def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ Створити оголошення", callback_data="menu:new")],
            [
                InlineKeyboardButton(text="📦 Мої оголошення", callback_data="menu:my"),
                InlineKeyboardButton(text="🔨 Мої аукціони", callback_data="menu:myauc"),
            ],
            [
                InlineKeyboardButton(text="🔎 Пошук товарів", callback_data="menu:search"),
                InlineKeyboardButton(text="❤️ Обране", callback_data="menu:fav"),
            ],
            [
                InlineKeyboardButton(text="🔔 Мої сповіщення", callback_data="menu:notify"),
            ],
            [InlineKeyboardButton(text="ℹ️ Правила та допомога", callback_data="menu:rules")],
        ]
    )


def categories_kb() -> InlineKeyboardMarkup:
    """Кнопки лише тих категорій, які мають реальну гілку в групі."""
    cats = available_categories(HARDCODED_TOPICS)
    rows = [
        [InlineKeyboardButton(text=cat["title"], callback_data=f"cat:{cat['key']}")]
        for cat in cats
    ]
    rows.append([InlineKeyboardButton(text="🏠 Головне меню", callback_data="menu:home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def subcategories_kb(category_key: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=title, callback_data=f"sub:{index}")]
        for index, title in enumerate(subcategories(category_key))
    ]
    rows.append(
        [
            InlineKeyboardButton(text="⬅️ Назад", callback_data="wizard:back"),
            InlineKeyboardButton(text="❌ Скасувати", callback_data="wizard:cancel"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def photos_kb(count: int) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="✅ Далі", callback_data="photos:done"),
            InlineKeyboardButton(text=f"🗑 Очистити ({count})", callback_data="photos:clear"),
        ],
        [
            InlineKeyboardButton(text="⬅️ Назад", callback_data="wizard:back"),
            InlineKeyboardButton(text="❌ Скасувати", callback_data="wizard:cancel"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def price_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="💰 Вказати ціну", callback_data="price:fixed")],
            [
                InlineKeyboardButton(text="🤝 Договірна", callback_data="price:deal"),
                InlineKeyboardButton(text="🎁 Безкоштовно", callback_data="price:free"),
            ],
            [
                InlineKeyboardButton(text="⬅️ Назад", callback_data="wizard:back"),
                InlineKeyboardButton(text="❌ Скасувати", callback_data="wizard:cancel"),
            ],
        ]
    )


DELIVERY_OPTIONS = [
    ("nova", "📦 Нова пошта"),
    ("ukr", "📮 Укрпошта"),
    ("pickup", "🏬 Самовивіз"),
    ("meet", "🤝 Особиста зустріч"),
    ("other", "🚚 Інше"),
]


def delivery_kb(selected) -> InlineKeyboardMarkup:
    selected = set(selected or [])
    rows = []
    for key, label in DELIVERY_OPTIONS:
        mark = "✅ " if key in selected else ""
        rows.append(
            [InlineKeyboardButton(text=mark + label, callback_data=f"deliv:{key}")]
        )
    rows.append([InlineKeyboardButton(text="➡️ Далі", callback_data="deliv:done")])
    rows.append(
        [
            InlineKeyboardButton(text="⬅️ Назад", callback_data="wizard:back"),
            InlineKeyboardButton(text="❌ Скасувати", callback_data="wizard:cancel"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def delivery_label(keys) -> str:
    mapping = dict(DELIVERY_OPTIONS)
    return ", ".join(mapping[key].split(" ", 1)[1] for key in keys if key in mapping)


def contact_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="👤 Мій Telegram-профіль", callback_data="contact:username"
                )
            ],
            [
                InlineKeyboardButton(
                    text="🔒 Через бота (приховати)", callback_data="contact:bot"
                )
            ],
            [
                InlineKeyboardButton(text="⬅️ Назад", callback_data="wizard:back"),
                InlineKeyboardButton(text="❌ Скасувати", callback_data="wizard:cancel"),
            ],
        ]
    )


def preview_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✅ Опублікувати", callback_data="preview:publish")],
            [InlineKeyboardButton(text="✏️ Редагувати", callback_data="preview:edit")],
            [InlineKeyboardButton(text="❌ Скасувати", callback_data="wizard:cancel")],
        ]
    )


def edit_fields_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📦 Назва", callback_data="edit:title"),
                InlineKeyboardButton(text="📝 Опис", callback_data="edit:description"),
            ],
            [
                InlineKeyboardButton(text="💰 Ціна", callback_data="edit:price"),
                InlineKeyboardButton(text="📍 Місто", callback_data="edit:city"),
            ],
            [
                InlineKeyboardButton(text="🚚 Доставка", callback_data="edit:delivery"),
                InlineKeyboardButton(text="👤 Контакт", callback_data="edit:contact"),
            ],
            [InlineKeyboardButton(text="🖼 Фото", callback_data="edit:photos")],
            [InlineKeyboardButton(text="⬅️ До перегляду", callback_data="preview:show")],
        ]
    )


def draft_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="▶️ Продовжити чернетку", callback_data="draft:continue")],
            [InlineKeyboardButton(text="🆕 Почати нове", callback_data="draft:new")],
        ]
    )


def cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="❌ Скасувати", callback_data="wizard:cancel")]
        ]
    )


def notifications_kb(subscribed: set[str]) -> InlineKeyboardMarkup:
    """Кнопки категорій з позначкою ✅/⬜ для підписки на новини."""
    rows = []
    for cat in available_categories(HARDCODED_TOPICS):
        mark = "✅ " if cat["key"] in subscribed else "⬜ "
        rows.append(
            [
                InlineKeyboardButton(
                    text=mark + cat["title"], callback_data=f"notif:{cat['key']}"
                )
            ]
        )
    rows.append(
        [InlineKeyboardButton(text="🏠 Головне меню", callback_data="menu:home")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def bot_start_url(payload: str = "new") -> str | None:
    if not bot_username:
        return None
    return f"https://t.me/{bot_username}?start={payload}"


def ad_contact_kb(ad_id: int, url: str | None, *, is_auction: bool = False) -> InlineKeyboardMarkup:
    rows = []
    if is_auction:
        if bot_username:
            bid_url = f"https://t.me/{bot_username}?start=bid_{ad_id}"
            rows.append([InlineKeyboardButton(text="🔨 Зробити ставку", url=bid_url)])
            rows.append([
                InlineKeyboardButton(text="📊 Ставки / статус", url=bid_url),
            ])
        else:
            rows.append([InlineKeyboardButton(text="🔨 Зробити ставку", callback_data=f"bid:open:{ad_id}")])
    if url:
        button = InlineKeyboardButton(text="💬 Написати продавцю", url=url)
    elif bot_username:
        link = f"https://t.me/{bot_username}?start=contact_{ad_id}"
        button = InlineKeyboardButton(text="💬 Написати через бота", url=link)
    else:
        button = InlineKeyboardButton(
            text="💬 Написати через бота", callback_data=f"ad:contact:{ad_id}"
        )
    rows.append([button])
    action_row = [
        InlineKeyboardButton(text="❤️ В обране", callback_data=f"fav:add:{ad_id}")
    ]
    create_url = bot_start_url("new")
    if create_url:
        action_row.append(InlineKeyboardButton(text="➕ Створити оголошення", url=create_url))
    rows.append(action_row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def ad_edit_kb(ad_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="📦 Назва", callback_data=f"adef:{ad_id}:title"
                ),
                InlineKeyboardButton(
                    text="📝 Опис", callback_data=f"adef:{ad_id}:description"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="💰 Ціна", callback_data=f"adef:{ad_id}:price"
                ),
                InlineKeyboardButton(
                    text="📍 Місто", callback_data=f"adef:{ad_id}:city"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="🚚 Доставка", callback_data=f"adef:{ad_id}:delivery"
                ),
                InlineKeyboardButton(
                    text="👤 Контакт", callback_data=f"adef:{ad_id}:contact"
                ),
            ],
            [
                InlineKeyboardButton(
                    text="⬅️ До моїх оголошень", callback_data="menu:my"
                )
            ],
        ]
    )


def prompt_kb(bot_username: str, chat_id: int, thread_id: int) -> InlineKeyboardMarkup:
    url = f"https://t.me/{bot_username}?start={chat_id}_{thread_id}"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="➕ Створити оголошення", url=url)]
        ]
    )


# ===========================================================================
# 5. КРОКИ МАЙСТРА
# ===========================================================================

class AdForm(StatesGroup):
    category = State()
    subcategory = State()
    photos = State()
    title = State()
    description = State()
    price = State()
    price_value = State()
    auction_start = State()
    auction_step = State()
    auction_duration = State()
    city = State()
    delivery = State()
    contact = State()
    preview = State()


class ContactForm(StatesGroup):
    """Написання повідомлення продавцю або відповіді покупцю."""

    compose = State()


class SearchForm(StatesGroup):
    """Очікування пошукового запиту."""

    query = State()


class AdEditForm(StatesGroup):
    """Редагування вже опублікованого оголошення."""

    title = State()
    description = State()
    city = State()
    price = State()
    price_value = State()
    delivery = State()


class BidForm(StatesGroup):
    """Введення своєї ставки."""
    amount = State()


# ===========================================================================
# 6. БАЗА ДАНИХ
# ===========================================================================

def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT,
    full_name TEXT,
    created_at TEXT NOT NULL,
    last_seen TEXT
);

CREATE TABLE IF NOT EXISTS categories (
    key TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS subcategories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category_key TEXT NOT NULL,
    title TEXT NOT NULL,
    sort INTEGER NOT NULL DEFAULT 0,
    UNIQUE (category_key, title)
);

CREATE TABLE IF NOT EXISTS topics (
    chat_id INTEGER NOT NULL,
    thread_id INTEGER NOT NULL,
    name TEXT,
    category_key TEXT,
    updated_at TEXT,
    PRIMARY KEY (chat_id, thread_id)
);

CREATE TABLE IF NOT EXISTS ads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    category_key TEXT,
    subcategory TEXT,
    title TEXT,
    description TEXT,
    price_kind TEXT,
    price_value INTEGER,
    city TEXT,
    delivery TEXT,
    contact_mode TEXT,
    contact_username TEXT,
    chat_id INTEGER,
    thread_id INTEGER,
    group_message_ids TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    published_at TEXT,
    expires_at TEXT
);

CREATE TABLE IF NOT EXISTS ad_photos (
    ad_id INTEGER NOT NULL,
    file_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY (ad_id, position)
);

CREATE TABLE IF NOT EXISTS drafts (
    user_id INTEGER PRIMARY KEY,
    step TEXT,
    data TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS favorites (
    user_id INTEGER NOT NULL,
    ad_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, ad_id)
);

CREATE TABLE IF NOT EXISTS subscriptions (
    user_id INTEGER NOT NULL,
    category_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, category_key)
);

CREATE TABLE IF NOT EXISTS admin_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_id INTEGER,
    action TEXT,
    payload TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ads_user ON ads(user_id, status);
CREATE INDEX IF NOT EXISTS idx_ads_status ON ads(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_ads_published ON ads(chat_id, thread_id);
CREATE INDEX IF NOT EXISTS idx_topics_cat ON topics(chat_id, category_key);
CREATE INDEX IF NOT EXISTS idx_fav_user ON favorites(user_id);
CREATE INDEX IF NOT EXISTS idx_subs_cat ON subscriptions(category_key);

CREATE TABLE IF NOT EXISTS bids (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ad_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    username TEXT,
    full_name TEXT,
    amount INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bids_ad ON bids(ad_id, amount DESC);
"""


@asynccontextmanager
async def _connect():
    conn = await aiosqlite.connect(DB_PATH)
    conn.row_factory = aiosqlite.Row
    try:
        await conn.execute("PRAGMA journal_mode=WAL")
        await conn.execute("PRAGMA synchronous=NORMAL")
        await conn.execute("PRAGMA foreign_keys=ON")
        await conn.execute("PRAGMA busy_timeout=5000")
        yield conn
    finally:
        await conn.close()


async def init_db():
    async with _connect() as conn:
        await conn.executescript(SCHEMA)
        # М'яка міграція для старих баз (без втрати даних).
        for col, ddl in [
            ("auction", "ALTER TABLE ads ADD COLUMN auction INTEGER NOT NULL DEFAULT 0"),
            ("start_price", "ALTER TABLE ads ADD COLUMN start_price INTEGER"),
            ("bid_step", "ALTER TABLE ads ADD COLUMN bid_step INTEGER"),
            ("current_bid", "ALTER TABLE ads ADD COLUMN current_bid INTEGER"),
            ("current_bidder_id", "ALTER TABLE ads ADD COLUMN current_bidder_id INTEGER"),
            ("current_bidder_name", "ALTER TABLE ads ADD COLUMN current_bidder_name TEXT"),
            ("auction_end_at", "ALTER TABLE ads ADD COLUMN auction_end_at TEXT"),
            ("bid_count", "ALTER TABLE ads ADD COLUMN bid_count INTEGER NOT NULL DEFAULT 0"),
        ]:
            try:
                await conn.execute(ddl)
            except Exception:
                pass
        for sort, cat in enumerate(CATEGORIES, start=1):
            await conn.execute(
                "INSERT OR REPLACE INTO categories (key, title, sort) VALUES (?, ?, ?)",
                (cat["key"], cat["title"], sort),
            )
            for sub_sort, sub in enumerate(cat["subs"], start=1):
                await conn.execute(
                    "INSERT OR IGNORE INTO subcategories (category_key, title, sort) "
                    "VALUES (?, ?, ?)",
                    (cat["key"], sub, sub_sort),
                )
        await conn.commit()


async def upsert_user(user_id: int, username: str | None, full_name: str | None):
    async with _connect() as conn:
        await conn.execute(
            "INSERT INTO users (id, username, full_name, created_at, last_seen) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET username=excluded.username, "
            "full_name=excluded.full_name, last_seen=excluded.last_seen",
            (user_id, username or "", full_name or "", now(), now()),
        )
        await conn.commit()


async def replace_topics(chat_id: int, topics):
    """topics: список dict(thread_id, name, category_key)."""
    async with _connect() as conn:
        await conn.execute("DELETE FROM topics WHERE chat_id=?", (chat_id,))
        for topic in topics:
            await conn.execute(
                "INSERT INTO topics (chat_id, thread_id, name, category_key, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    chat_id,
                    topic["thread_id"],
                    topic.get("name") or "",
                    topic.get("category_key"),
                    now(),
                ),
            )
        await conn.commit()


async def get_topics(chat_id: int):
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT thread_id, name, category_key FROM topics "
            "WHERE chat_id=? ORDER BY thread_id",
            (chat_id,),
        )
        return await cur.fetchall()


async def get_topic(chat_id: int, thread_id: int):
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT thread_id, name, category_key FROM topics "
            "WHERE chat_id=? AND thread_id=?",
            (chat_id, thread_id),
        )
        return await cur.fetchone()


async def find_topic_for_category(chat_id: int, category_key: str):
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT thread_id, name, category_key FROM topics "
            "WHERE chat_id=? AND category_key=? LIMIT 1",
            (chat_id, category_key),
        )
        return await cur.fetchone()


async def create_ad(data: dict) -> int:
    delivery = data.get("delivery")
    if isinstance(delivery, list):
        delivery = ", ".join(delivery)
    async with _connect() as conn:
        cur = await conn.execute(
            "INSERT INTO ads (user_id, status, category_key, subcategory, title, "
            "description, price_kind, price_value, city, delivery, contact_mode, "
            "contact_username, created_at, auction, start_price, bid_step, "
            "current_bid, auction_end_at, bid_count) "
            "VALUES (?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                data["user_id"],
                data.get("category_key"),
                data.get("subcategory"),
                data.get("title"),
                data.get("description"),
                data.get("price_kind"),
                data.get("price_value"),
                data.get("city"),
                delivery,
                data.get("contact_mode"),
                data.get("contact_username"),
                now(),
                1 if data.get("auction") else 0,
                data.get("start_price"),
                data.get("bid_step"),
                data.get("current_bid"),
                data.get("auction_end_at"),
                int(data.get("bid_count") or 0),
            ),
        )
        ad_id = cur.lastrowid
        for position, file_id in enumerate(data.get("photos") or []):
            await conn.execute(
                "INSERT INTO ad_photos (ad_id, file_id, position) VALUES (?, ?, ?)",
                (ad_id, file_id, position),
            )
        await conn.commit()
        return ad_id


async def mark_ad_published(ad_id: int, chat_id: int, thread_id: int, message_ids):
    published = datetime.now()
    expires = published + timedelta(days=AD_TTL_DAYS)
    async with _connect() as conn:
        await conn.execute(
            "UPDATE ads SET status='active', chat_id=?, thread_id=?, "
            "group_message_ids=?, published_at=?, expires_at=?, updated_at=? "
            "WHERE id=?",
            (
                chat_id,
                thread_id,
                json.dumps(message_ids),
                published.isoformat(timespec="seconds"),
                expires.isoformat(timespec="seconds"),
                now(),
                ad_id,
            ),
        )
        await conn.commit()


async def update_ad_messages(ad_id: int, message_ids):
    """Оновлює id повідомлень у групі, не змінюючи дату публікації."""
    async with _connect() as conn:
        await conn.execute(
            "UPDATE ads SET group_message_ids=?, updated_at=? WHERE id=?",
            (json.dumps(message_ids), now(), ad_id),
        )
        await conn.commit()


EDITABLE_AD_FIELDS = {
    "title",
    "description",
    "price_kind",
    "price_value",
    "city",
    "delivery",
    "contact_mode",
    "contact_username",
}


async def update_ad_field(ad_id: int, field: str, value):
    if field not in EDITABLE_AD_FIELDS:
        raise ValueError(f"Field {field!r} is not editable")
    async with _connect() as conn:
        await conn.execute(
            f"UPDATE ads SET {field}=?, updated_at=? WHERE id=?",
            (value, now(), ad_id),
        )
        await conn.commit()


async def get_ad(ad_id: int):
    async with _connect() as conn:
        cur = await conn.execute("SELECT * FROM ads WHERE id=?", (ad_id,))
        return await cur.fetchone()


async def get_ad_photos(ad_id: int) -> list[str]:
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT file_id FROM ad_photos WHERE ad_id=? ORDER BY position",
            (ad_id,),
        )
        rows = await cur.fetchall()
        return [row["file_id"] for row in rows]


async def get_user_ads(user_id: int, limit: int = 100):
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT * FROM ads WHERE user_id=? AND status='active' "
            "AND (expires_at IS NULL OR expires_at >= ?) "
            "ORDER BY id ASC LIMIT ?",
            (user_id, now(), limit),
        )
        return await cur.fetchall()


async def count_user_ads_in_thread_today(user_id: int, chat_id: int, thread_id: int) -> int:
    day_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT COUNT(*) AS c FROM ads "
            "WHERE user_id=? AND chat_id=? AND thread_id=? AND status='active' "
            "AND published_at IS NOT NULL AND published_at >= ?",
            (user_id, chat_id, thread_id, day_start),
        )
        row = await cur.fetchone()
        return int(row["c"] if row else 0)


async def get_last_user_publish_time(user_id: int):
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT published_at FROM ads WHERE user_id=? AND published_at IS NOT NULL "
            "ORDER BY published_at DESC LIMIT 1",
            (user_id,),
        )
        row = await cur.fetchone()
        if not row or not row["published_at"]:
            return None
        return _parse_dt(row["published_at"])


async def get_user_auction_ads(user_id: int, limit: int = 100):
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT * FROM ads WHERE user_id=? AND status='active' AND auction=1 "
            "AND (expires_at IS NULL OR expires_at >= ?) "
            "ORDER BY id ASC LIMIT ?",
            (user_id, now(), limit),
        )
        return await cur.fetchall()


async def get_bids(ad_id: int, limit: int = 10):
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT * FROM bids WHERE ad_id=? ORDER BY amount DESC, id DESC LIMIT ?",
            (ad_id, limit),
        )
        return await cur.fetchall()


async def place_bid(ad_id: int, user_id: int, username: str, full_name: str,
                    amount: int) -> tuple[bool, str, dict | None]:
    """Ставить ставку. Повертає (ok, message, updated_ad_data)."""
    async with _connect() as conn:
        cur = await conn.execute("SELECT * FROM ads WHERE id=?", (ad_id,))
        ad = await cur.fetchone()
        if not ad:
            return False, "Оголошення не знайдено.", None
        if not ad["auction"]:
            return False, "Це не аукціон.", None
        if ad["status"] != "active":
            return False, "Аукціон уже неактивний.", None
        end_at = _parse_dt(ad["auction_end_at"])
        if end_at and datetime.now() >= end_at:
            return False, "Аукціон уже завершився.", None
        if int(ad["user_id"]) == int(user_id):
            return False, "Не можна ставити на свій аукціон.", None

        start_price = int(ad["start_price"] or ad["price_value"] or 0)
        step = int(ad["bid_step"] or 1)
        current = ad["current_bid"]
        min_bid = (int(current) + step) if current is not None else start_price
        if amount < min_bid:
            return False, f"Мінімальна ставка зараз: {money(min_bid)} грн.", None

        # Перевіряємо ще раз актуальну ставку.
        cur2 = await conn.execute("SELECT current_bid FROM ads WHERE id=?", (ad_id,))
        row2 = await cur2.fetchone()
        current2 = row2["current_bid"] if row2 else current
        min_bid2 = (int(current2) + step) if current2 is not None else start_price
        if amount < min_bid2:
            return False, f"Хтось уже підняв ставку. Мінімум зараз: {money(min_bid2)} грн.", None

        await conn.execute(
            "INSERT INTO bids (ad_id, user_id, username, full_name, amount, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (ad_id, user_id, username or "", full_name or "", amount, now()),
        )
        await conn.execute(
            "UPDATE ads SET current_bid=?, current_bidder_id=?, current_bidder_name=?, "
            "bid_count=bid_count+1, updated_at=? WHERE id=?",
            (amount, user_id, full_name or username or str(user_id), now(), ad_id),
        )
        await conn.commit()

        cur3 = await conn.execute("SELECT * FROM ads WHERE id=?", (ad_id,))
        updated = await cur3.fetchone()
        return True, "ok", dict(updated)


async def get_expired_ads(limit: int = 50):
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT * FROM ads WHERE status='active' AND expires_at IS NOT NULL "
            "AND expires_at < ? ORDER BY id LIMIT ?",
            (now(), limit),
        )
        return await cur.fetchall()


async def mark_ad_expired(ad_id: int):
    async with _connect() as conn:
        await conn.execute(
            "UPDATE ads SET status='expired', updated_at=? WHERE id=?",
            (now(), ad_id),
        )
        await conn.commit()


async def fix_ads_owner(old_user_id: int, new_user_id: int) -> int:
    """Виправляє старі оголошення, створені від імені бота.

    Через помилку в майстрі (натиснута кнопка «Створити оголошення»)
    оголошення зберігалися з user_id бота. Повертаємо їх адміністратору,
    щоб вони з'явилися в «Моїх оголошеннях» і їх можна було видалити.
    """
    if not old_user_id or not new_user_id or old_user_id == new_user_id:
        return 0
    async with _connect() as conn:
        cur = await conn.execute(
            "UPDATE ads SET user_id=? WHERE user_id=?",
            (new_user_id, old_user_id),
        )
        moved = cur.rowcount or 0
        # Чернетки, збережені під id бота, небезпечні — прибираємо.
        await conn.execute("DELETE FROM drafts WHERE user_id=?", (old_user_id,))
        await conn.commit()
        return int(moved)


async def delete_ad(ad_id: int):
    async with _connect() as conn:
        await conn.execute("DELETE FROM ad_photos WHERE ad_id=?", (ad_id,))
        await conn.execute("DELETE FROM favorites WHERE ad_id=?", (ad_id,))
        await conn.execute("DELETE FROM ads WHERE id=?", (ad_id,))
        await conn.commit()


async def add_favorite(user_id: int, ad_id: int):
    async with _connect() as conn:
        await conn.execute(
            "INSERT OR IGNORE INTO favorites (user_id, ad_id, created_at) "
            "VALUES (?, ?, ?)",
            (user_id, ad_id, now()),
        )
        await conn.commit()


async def remove_favorite(user_id: int, ad_id: int):
    async with _connect() as conn:
        await conn.execute(
            "DELETE FROM favorites WHERE user_id=? AND ad_id=?",
            (user_id, ad_id),
        )
        await conn.commit()


async def is_favorite(user_id: int, ad_id: int) -> bool:
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT 1 FROM favorites WHERE user_id=? AND ad_id=?",
            (user_id, ad_id),
        )
        return await cur.fetchone() is not None


async def get_user_favorites(user_id: int, limit: int = 100):
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT a.* FROM favorites f JOIN ads a ON a.id = f.ad_id "
            "WHERE f.user_id=? AND a.status='active' "
            "ORDER BY f.created_at DESC LIMIT ?",
            (user_id, limit),
        )
        return await cur.fetchall()


async def search_ads(query: str, limit: int = 20):
    """Пошук активних оголошень за назвою/описом/містом.

    Фільтруємо в Python, бо SQLite LOWER() не працює з кирилицею.
    """
    needle = " ".join((query or "").lower().split())
    if not needle:
        return []
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT * FROM ads WHERE status='active' "
            "AND (expires_at IS NULL OR expires_at >= ?) "
            "ORDER BY id DESC LIMIT 500",
            (now(),),
        )
        rows = await cur.fetchall()

    found = []
    for ad in rows:
        haystack = " ".join(
            [
                ad["title"] or "",
                ad["description"] or "",
                ad["city"] or "",
                ad["subcategory"] or "",
                ad["category_key"] or "",
                CATEGORY_TITLE.get(ad["category_key"] or "", ""),
            ]
        ).lower()
        if needle in haystack:
            found.append(ad)
            if len(found) >= limit:
                break
    return found


async def get_subscriptions(user_id: int) -> set[str]:
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT category_key FROM subscriptions WHERE user_id=?",
            (user_id,),
        )
        rows = await cur.fetchall()
        return {row["category_key"] for row in rows}


async def toggle_subscription(user_id: int, category_key: str) -> bool:
    """Повертає True, якщо підписку увімкнено."""
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT 1 FROM subscriptions WHERE user_id=? AND category_key=?",
            (user_id, category_key),
        )
        exists = await cur.fetchone() is not None
        if exists:
            await conn.execute(
                "DELETE FROM subscriptions WHERE user_id=? AND category_key=?",
                (user_id, category_key),
            )
        else:
            await conn.execute(
                "INSERT INTO subscriptions (user_id, category_key, created_at) "
                "VALUES (?, ?, ?)",
                (user_id, category_key, now()),
            )
        await conn.commit()
        return not exists


async def get_subscribers(category_key: str) -> list[int]:
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT user_id FROM subscriptions WHERE category_key=?",
            (category_key,),
        )
        rows = await cur.fetchall()
        return [int(row["user_id"]) for row in rows]


async def save_draft(user_id: int, step: str, data: dict):
    async with _connect() as conn:
        await conn.execute(
            "INSERT INTO drafts (user_id, step, data, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET step=excluded.step, "
            "data=excluded.data, updated_at=excluded.updated_at",
            (user_id, step, json.dumps(data, ensure_ascii=False), now()),
        )
        await conn.commit()


async def get_draft(user_id: int):
    async with _connect() as conn:
        cur = await conn.execute(
            "SELECT step, data FROM drafts WHERE user_id=?", (user_id,)
        )
        row = await cur.fetchone()
        if not row:
            return None
        return {"step": row["step"], "data": json.loads(row["data"])}


async def delete_draft(user_id: int):
    async with _connect() as conn:
        await conn.execute("DELETE FROM drafts WHERE user_id=?", (user_id,))
        await conn.commit()


# ===========================================================================
# 7. СТАН ПРОЦЕСУ
# ===========================================================================

bot_username = ""

# (chat_id, thread_id) -> {"message_id": int, "ts": float}
prompts: dict[tuple[int, int], dict] = {}

router = Router()


# ===========================================================================
# 8. ПРИВАТНИЙ ЧАТ: МЕНЮ І МАЙСТЕР
# ===========================================================================

async def _persist(state: FSMContext):
    uid = (await state.get_data()).get("user_id")
    if not uid:
        return
    step = ((await state.get_state()) or "").split(":")[-1]
    if step:
        await save_draft(uid, step, await state.get_data())


def _user_data(message: Message, user=None) -> dict:
    """Дані користувача для майстра.

    Важливо: для callback-кнопок ``message.from_user`` — це БОТ, а не
    людина (повідомлення з меню надіслав бот). Тому справжнього
    користувача передаємо окремо через ``user``.
    """
    user = user or message.from_user
    return {
        "user_id": user.id,
        "username": user.username or "",
        "full_name": user.full_name,
        "photos": [],
        "delivery_keys": [],
        "delivery": [],
    }


async def _start_new(message: Message, state: FSMContext,
                     category_key: str | None = None,
                     chat_id: int | None = None,
                     thread_id: int | None = None,
                     user=None):
    data = _user_data(message, user)
    if category_key:
        data["category_key"] = category_key
    if chat_id:
        data["chat_id"] = chat_id
    if thread_id:
        data["thread_id"] = thread_id
    await state.set_data(data)
    if category_key:
        await _ask_subcategory_or_photos(message, state)
    else:
        await state.set_state(AdForm.category)
        await message.answer(
            "➕ <b>Нове оголошення</b>\n\n"
            "Крок 1 із 9. Оберіть категорію товару:",
            reply_markup=categories_kb(),
        )


async def _ask_subcategory_or_photos(message: Message, state: FSMContext):
    data = await state.get_data()
    cat = data.get("category_key")
    subs = subcategories(cat)
    if subs:
        await state.set_state(AdForm.subcategory)
        await message.answer(
            "Оберіть підкатегорію:", reply_markup=subcategories_kb(cat)
        )
    else:
        await _ask_photos(message, state)


async def _ask_photos(message: Message, state: FSMContext):
    data = await state.get_data()
    count = len(data.get("photos") or [])
    await state.set_state(AdForm.photos)
    await _persist(state)
    await message.answer(
        f"📸 <b>Крок 2 із 9. Фотографії</b>\n\n"
        f"Надішліть до {MAX_PHOTOS} фото товару (можна альбомом).\n"
        f"Додано: {count}/{MAX_PHOTOS}.",
        reply_markup=photos_kb(count),
    )


async def _ask_title(message: Message, state: FSMContext):
    await state.set_state(AdForm.title)
    await _persist(state)
    await message.answer(
        "📦 <b>Крок 3 із 9. Назва товару</b>\n\n"
        "Напишіть назву товару.\n"
        "<i>Порада: можна написати одразу все в одному повідомленні, наприклад:\n"
        "«Телевізор Samsung, 2000 грн, Львів, хороший стан» — бот спробує сам розібрати.</i>",
        reply_markup=cancel_kb(),
    )


async def _ask_description(message: Message, state: FSMContext):
    await state.set_state(AdForm.description)
    await _persist(state)
    await message.answer(
        "📝 <b>Крок 4 із 9. Опис</b>\n\n"
        "Опишіть товар: стан, комплектація, деталі.\n"
        "Можна коротко або детально — як зручно.",
        reply_markup=cancel_kb(),
    )


async def _ask_price(message: Message, state: FSMContext):
    data = await state.get_data()
    if data.get("category_key") == "аукціон":
        await state.set_state(AdForm.auction_start)
        await _persist(state)
        await message.answer(
            "🔨 <b>Аукціон: стартова ціна</b>\n\n"
            "Введіть стартову ціну в гривнях (числом).\n"
            "Наприклад: <code>500</code>",
            reply_markup=cancel_kb(),
        )
        return
    await state.set_state(AdForm.price)
    await _persist(state)
    await message.answer(
        "💰 <b>Крок 5 із 9. Ціна</b>\n\nОберіть варіант:",
        reply_markup=price_kb(),
    )


async def _ask_auction_step(message: Message, state: FSMContext):
    await state.set_state(AdForm.auction_step)
    await _persist(state)
    await message.answer(
        "➕ <b>Аукціон: крок ставки</b>\n\n"
        "На скільки мінімум можна піднімати ставку?\n"
        "Наприклад: <code>50</code>",
        reply_markup=cancel_kb(),
    )


async def _ask_auction_duration(message: Message, state: FSMContext):
    await state.set_state(AdForm.auction_duration)
    await _persist(state)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="12 годин", callback_data="auc_dur:12h"),
             InlineKeyboardButton(text="1 день", callback_data="auc_dur:1d")],
            [InlineKeyboardButton(text="3 дні", callback_data="auc_dur:3d"),
             InlineKeyboardButton(text="7 днів", callback_data="auc_dur:7d")],
            [InlineKeyboardButton(text="❌ Скасувати", callback_data="wizard:cancel")],
        ]
    )
    await message.answer(
        "⏳ <b>Аукціон: тривалість</b>\n\n"
        "Скільки часу триватиме аукціон?",
        reply_markup=kb,
    )


async def _ask_city(message: Message, state: FSMContext):
    await state.set_state(AdForm.city)
    await _persist(state)
    await message.answer(
        "📍 <b>Крок 6 із 9. Місто</b>\n\nНапишіть назву міста.",
        reply_markup=cancel_kb(),
    )


async def _ask_delivery(message: Message, state: FSMContext):
    data = await state.get_data()
    await state.set_state(AdForm.delivery)
    await _persist(state)
    await message.answer(
        "🚚 <b>Крок 7 із 9. Доставка</b>\n\nОберіть один або кілька варіантів:",
        reply_markup=delivery_kb(data.get("delivery_keys") or []),
    )


async def _ask_contact(message: Message, state: FSMContext):
    await state.set_state(AdForm.contact)
    await _persist(state)
    await message.answer(
        "👤 <b>Крок 8 із 9. Контакт продавця</b>\n\n"
        "Показати ваш Telegram-профіль чи приховати контакт і приймати "
        "повідомлення через бота?",
        reply_markup=contact_kb(),
    )


async def _show_preview(message: Message, state: FSMContext):
    data = await state.get_data()
    await state.set_state(AdForm.preview)
    await _persist(state)
    await message.answer(preview_text(data), reply_markup=preview_kb())


async def _prompt_step(message: Message, state: FSMContext, step: str):
    if step == "category":
        await state.set_state(AdForm.category)
        await message.answer("Оберіть категорію:", reply_markup=categories_kb())
    elif step == "subcategory":
        await _ask_subcategory_or_photos(message, state)
    elif step == "photos":
        await _ask_photos(message, state)
    elif step == "title":
        await _ask_title(message, state)
    elif step == "description":
        await _ask_description(message, state)
    elif step == "price":
        await _ask_price(message, state)
    elif step == "price_value":
        await state.set_state(AdForm.price_value)
        await message.answer("Введіть ціну числом у гривнях:", reply_markup=cancel_kb())
    elif step == "auction_start":
        await _ask_price(message, state)
    elif step == "auction_step":
        await _ask_auction_step(message, state)
    elif step == "auction_duration":
        await _ask_auction_duration(message, state)
    elif step == "city":
        await _ask_city(message, state)
    elif step == "delivery":
        await _ask_delivery(message, state)
    elif step == "contact":
        await _ask_contact(message, state)
    else:
        await _show_preview(message, state)


def _ad_link(chat, message_id: int) -> str:
    if getattr(chat, "username", None):
        return f"https://t.me/{chat.username}/{message_id}"
    internal = str(chat.id)
    if internal.startswith("-100"):
        internal = internal[4:]
    elif internal.startswith("-"):
        internal = internal[1:]
    return f"https://t.me/c/{internal}/{message_id}"


def _user_label(user) -> str:
    """Як показати відправника в повідомленні іншій стороні."""
    if user is None:
        return "користувач"
    if user.username:
        return f"@{user.username}"
    if user.full_name:
        return escape(user.full_name)
    return f"користувач {user.id}"


def _reply_kb(ad_id: int, sender_id: int, for_seller: bool) -> InlineKeyboardMarkup:
    label = "↩️ Відповісти покупцю" if for_seller else "↩️ Відповісти продавцю"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=label,
                    callback_data=f"relay:{ad_id}:{sender_id}",
                )
            ]
        ]
    )


def _contact_prompt(ad) -> str:
    return (
        "💬 <b>Написати продавцю</b>\n\n"
        f"Оголошення: <b>{escape(ad['title'] or '')}</b>\n\n"
        "Напишіть повідомлення одним текстом — бот передасть його "
        "продавцю, а відповідь надішле вам сюди.\n\n"
        "Натисніть /cancel, щоб скасувати."
    )


async def _start_contact(message: Message, state: FSMContext, ad_id: int):
    """Початок діалогу «покупець → продавець» через бота."""
    ad = await get_ad(ad_id)
    if not ad:
        await message.answer("❌ Оголошення не знайдено.")
        return
    if ad["status"] != "active":
        await message.answer("❌ Це оголошення вже неактивне.")
        return
    if int(ad["user_id"]) == message.from_user.id:
        await message.answer("Це ваше оголошення — написати самому собі не можна 🙂")
        return
    if (ad["contact_mode"] or "") != "bot":
        uname = ad["contact_username"] or ""
        if uname:
            await message.answer(
                f"У продавця відкритий профіль: https://t.me/{uname}"
            )
        else:
            await message.answer("Продавець не залишив контакту для зв'язку.")
        return

    await state.set_state(ContactForm.compose)
    await state.set_data(
        {
            "contact_ad_id": int(ad["id"]),
            "contact_to": int(ad["user_id"]),
            "contact_role": "buyer",
        }
    )
    await message.answer(_contact_prompt(ad), reply_markup=cancel_kb())


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    if message.chat.type != "private" or not message.from_user:
        return
    await upsert_user(
        message.from_user.id, message.from_user.username, message.from_user.full_name
    )

    parts = (message.text or "").split(maxsplit=1)
    payload = parts[1].strip() if len(parts) > 1 else ""

    # «Написати через бота»: https://t.me/bot?start=contact_123
    if payload.startswith("contact_"):
        raw_id = payload.split("_", 1)[1]
        if raw_id.isdigit():
            await _start_contact(message, state, int(raw_id))
            return

    # Аукціон: https://t.me/bot?start=bid_123
    if payload.startswith("bid_"):
        raw_id = payload.split("_", 1)[1]
        if raw_id.isdigit():
            await _show_bid_screen(message, state, int(raw_id))
            return

    # Швидке створення оголошення з кнопки
    if payload in {"new", "create", "add"}:
        await _start_new(message, state, user=message.from_user)
        return

    if payload and "_" in payload:
        raw_chat, raw_thread = payload.split("_", 1)
        if raw_chat.lstrip("-").isdigit() and raw_thread.isdigit():
            chat_id, thread_id = int(raw_chat), int(raw_thread)
            topic = await get_topic(chat_id, thread_id)
            category_key = topic["category_key"] if topic else None
            if not category_key:
                hard = (HARDCODED_TOPICS or {}).get(thread_id)
                if hard and not is_ignored_topic(hard):
                    category_key = hard
            if not category_key:
                await message.answer(
                    "❌ Не бачу цю гілку в базі.\n"
                    "Адміністратор має виконати /scan у боті."
                )
                return
            await _start_new(
                message, state,
                category_key=category_key,
                chat_id=chat_id,
                thread_id=thread_id,
            )
            return

    await state.clear()
    await message.answer(WELCOME_TEXT, reply_markup=main_menu())


@router.callback_query(F.data == "menu:home")
async def menu_home(q: CallbackQuery, state: FSMContext):
    await q.answer()
    await state.clear()
    await q.message.answer("🏠 Головне меню. Оберіть дію:", reply_markup=main_menu())


@router.callback_query(F.data == "menu:rules")
async def menu_rules(q: CallbackQuery):
    await q.answer()
    await q.message.answer(RULES_TEXT)


@router.callback_query(F.data == "menu:search")
async def menu_search(q: CallbackQuery, state: FSMContext):
    await q.answer()
    await state.set_state(SearchForm.query)
    await q.message.answer(
        "🔎 <b>Пошук товарів</b>\n\n"
        "Напишіть слово для пошуку — назву товару, місто або частину опису.\n"
        "Наприклад: <i>iPhone</i>, <i>Київ</i>, <i>диски</i>.\n\n"
        "Натисніть /cancel, щоб скасувати.",
        reply_markup=cancel_kb(),
    )


@router.callback_query(F.data == "menu:notify")
async def menu_notify(q: CallbackQuery):
    await q.answer()
    subscribed = await get_subscriptions(q.from_user.id)
    await q.message.answer(
        NOTIFY_TEXT, reply_markup=notifications_kb(subscribed)
    )


@router.callback_query(F.data.startswith("notif:"))
async def notif_toggle(q: CallbackQuery):
    key = q.data.split(":", 1)[1]
    known = {cat["key"] for cat in available_categories(HARDCODED_TOPICS)}
    if key not in known:
        await q.answer("Невідома категорія", show_alert=True)
        return
    enabled = await toggle_subscription(q.from_user.id, key)
    await q.answer("✅ Сповіщення увімкнено" if enabled else "⬜ Сповіщення вимкнено")
    subscribed = await get_subscriptions(q.from_user.id)
    try:
        await q.message.edit_reply_markup(
            reply_markup=notifications_kb(subscribed)
        )
    except Exception:
        await q.message.answer(
            NOTIFY_TEXT, reply_markup=notifications_kb(subscribed)
        )


def _ad_public_link(chat_id, group_message_ids) -> str | None:
    """Посилання на повідомлення оголошення в групі."""
    if not chat_id or not group_message_ids:
        return None
    try:
        mids = json.loads(group_message_ids)
    except Exception:
        return None
    if not mids:
        return None
    internal = str(chat_id)
    if internal.startswith("-100"):
        internal = internal[4:]
    elif internal.startswith("-"):
        internal = internal[1:]
    return f"https://t.me/c/{internal}/{mids[0]}"


ADS_PAGE_SIZE = 5


def _ad_category_line(ad) -> str:
    category = CATEGORY_TITLE.get(ad["category_key"] or "", ad["category_key"] or "—")
    subcategory = (ad["subcategory"] or "").strip()
    if subcategory:
        return f"📂 {category} · {escape(subcategory)}"
    return f"📂 {category}"


def _ad_dates(ad) -> str:
    published = ad["published_at"] or ad["created_at"]
    expires = ad["expires_at"]
    if not expires and published:
        dt = _parse_dt(published)
        if dt:
            expires = (dt + timedelta(days=AD_TTL_DAYS)).isoformat(timespec="seconds")

    lines = [f"📅 Опубліковано: {_fmt_dt(published)}"]
    if expires:
        left = _days_left(expires)
        suffix = f" · залишилось {left} дн." if left is not None else ""
        lines.append(f"⏳ Діє до: {_fmt_dt(expires)}{suffix}")
    return "\n".join(lines)


async def _ads_view(user_id: int, favorites: bool = False, page: int = 0,
                    auctions_only: bool = False):
    """Текст і кнопки для «Мої оголошення», «Мої аукціони» або «Обране»."""
    if favorites:
        all_ads = await get_user_favorites(user_id)
    elif auctions_only:
        all_ads = await get_user_auction_ads(user_id)
    else:
        all_ads = await get_user_ads(user_id)

    if not all_ads:
        if favorites:
            text = (
                "❤️ <b>Обране</b>\n\n"
                "У вас поки немає збережених оголошень.\n\n"
                "Натисніть «❤️ В обране» під оголошенням у групі, "
                "і воно з'явиться тут."
            )
        elif auctions_only:
            text = (
                "🔨 <b>Мої аукціони</b>\n\n"
                "У вас поки немає активних аукціонів.\n\n"
                "Щоб створити аукціон, натисніть «➕ Створити оголошення» "
                "і оберіть категорію «Аукціон»."
            )
        else:
            text = (
                "📦 <b>Мої оголошення</b>\n\n"
                "У вас поки немає активних оголошень.\n\n"
                "Натисніть «➕ Створити оголошення», щоб розмістити перше."
            )
        markup = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="➕ Створити оголошення", callback_data="menu:new"
                    )
                ],
                [InlineKeyboardButton(text="🏠 Головне меню", callback_data="menu:home")],
            ]
        )
        return text, markup

    pages = max(1, (len(all_ads) + ADS_PAGE_SIZE - 1) // ADS_PAGE_SIZE)
    page = max(0, min(page, pages - 1))
    start = page * ADS_PAGE_SIZE
    ads = all_ads[start:start + ADS_PAGE_SIZE]

    if favorites:
        lines = [
            "❤️ <b>Обране</b>",
            "",
            "Оголошення, які ви зберегли. Натисніть «🔗 Відкрити», "
            "щоб переглянути його в групі.",
            "",
        ]
    elif auctions_only:
        lines = [
            "🔨 <b>Мої аукціони</b>",
            "",
            "Тут ваші активні лоти на аукціоні.",
            "Показано стартову/поточну ставку, кількість ставок і час завершення.",
            "",
        ]
    else:
        lines = [
            "📦 <b>Мої оголошення</b>",
            "",
            "Тут ваші активні оголошення (у порядку додавання).",
            "«✏️» — редагувати, «🗑» — видалити, «🔗» — відкрити в групі.",
            "",
        ]

    def short_title(value: str, limit: int = 28) -> str:
        value = " ".join((value or "").split())
        if len(value) <= limit:
            return value
        return value[: limit - 1].rstrip() + "…"

    rows = []
    for index, ad in enumerate(ads, start=1):
        number = start + index
        title = escape(ad["title"] or "")
        short = escape(short_title(ad["title"] or ""))
        lines.append(f"<b>Оголошення №{number}. {title}</b>")
        if not favorites:
            lines.append(_ad_category_line(ad))
        if ad["auction"] if "auction" in ad.keys() else False:
            start_price = int(ad["start_price"] or ad["price_value"] or 0)
            current = ad["current_bid"]
            bid_count = int(ad["bid_count"] or 0)
            lines.append(f"💰 Старт: {money(start_price)} грн")
            lines.append(f"📈 Поточна ставка: {(money(int(current)) + ' грн') if current is not None else 'ще немає'}")
            lines.append(f"👥 Ставок: {bid_count}")
            end_at = ad["auction_end_at"]
            if end_at:
                lines.append(f"⏳ Завершення: {_fmt_dt(end_at)} ({_fmt_left(end_at)})")
        else:
            lines.append(f"💰 {price_text(ad['price_kind'], ad['price_value'])}")
        city = escape(ad["city"] or "")
        if city:
            lines.append(f"📍 {city}")
        if not favorites and not (ad["auction"] if "auction" in ad.keys() else False):
            lines.append(_ad_dates(ad))
        lines.append("──────────────")

        link = _ad_public_link(ad["chat_id"], ad["group_message_ids"])
        if favorites:
            row = [
                InlineKeyboardButton(
                    text=f"💔 Прибрати №{number}",
                    callback_data=f"fav:del:{ad['id']}",
                )
            ]
            if link:
                row.insert(
                    0,
                    InlineKeyboardButton(
                        text=f"🔗 Відкрити №{number}", url=link
                    ),
                )
            rows.append(row)
        else:
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"№{number}. ✏️ {short}",
                        callback_data=f"adedit:{ad['id']}",
                    )
                ]
            )
            rows.append(
                [
                    InlineKeyboardButton(
                        text=f"№{number}. 🗑 Видалити",
                        callback_data=f"ad:del:{ad['id']}",
                    ),
                    *(
                        [InlineKeyboardButton(text=f"№{number}. 🔗 {short}", url=link)]
                        if link else []
                    ),
                ]
            )

    if pages > 1:
        if favorites:
            prefix = "favpage"
        elif auctions_only:
            prefix = "aucpage"
        else:
            prefix = "mypage"
        nav = []
        if page > 0:
            nav.append(
                InlineKeyboardButton(
                    text="⬅️ Назад", callback_data=f"{prefix}:{page - 1}"
                )
            )
        nav.append(
            InlineKeyboardButton(
                text=f"{page + 1} / {pages}", callback_data="noop"
            )
        )
        if page < pages - 1:
            nav.append(
                InlineKeyboardButton(
                    text="Далі ➡️", callback_data=f"{prefix}:{page + 1}"
                )
            )
        rows.append(nav)

    bottom = []
    if not favorites:
        bottom.append(
            InlineKeyboardButton(
                text="➕ Створити оголошення", callback_data="menu:new"
            )
        )
    bottom.append(
        InlineKeyboardButton(text="🏠 Головне меню", callback_data="menu:home")
    )
    rows.append(bottom)

    lines.append("")
    lines.append(f"<i>Показано {start + 1}–{start + len(ads)} із {len(all_ads)}</i>")
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


async def _show_ads(message: Message, user_id: int,
                    favorites: bool = False, page: int = 0,
                    edit: bool = False, auctions_only: bool = False):
    text, markup = await _ads_view(user_id, favorites, page, auctions_only=auctions_only)
    if edit:
        try:
            await message.edit_text(
                text,
                reply_markup=markup,
                disable_web_page_preview=True,
            )
            return
        except Exception:
            pass
    await message.answer(
        text, reply_markup=markup, disable_web_page_preview=True
    )


@router.callback_query(F.data == "menu:my")
async def menu_my(q: CallbackQuery):
    await q.answer()
    await _show_ads(q.message, q.from_user.id, favorites=False)


@router.callback_query(F.data == "menu:myauc")
async def menu_my_auctions(q: CallbackQuery):
    await q.answer()
    await _show_ads(q.message, q.from_user.id, favorites=False, auctions_only=True)


@router.callback_query(F.data == "menu:fav")
async def menu_fav(q: CallbackQuery):
    await q.answer()
    await _show_ads(q.message, q.from_user.id, favorites=True)


@router.callback_query(F.data == "noop")
async def noop(q: CallbackQuery):
    await q.answer()


@router.callback_query(F.data.startswith("mypage:"))
async def my_ads_page(q: CallbackQuery):
    try:
        page = int(q.data.split(":", 1)[1])
    except ValueError:
        page = 0
    await q.answer()
    await _show_ads(q.message, q.from_user.id, favorites=False, page=page, edit=True)


@router.callback_query(F.data.startswith("aucpage:"))
async def my_auc_page(q: CallbackQuery):
    try:
        page = int(q.data.split(":", 1)[1])
    except ValueError:
        page = 0
    await q.answer()
    await _show_ads(q.message, q.from_user.id, favorites=False, page=page, edit=True, auctions_only=True)


@router.callback_query(F.data.startswith("favpage:"))
async def fav_ads_page(q: CallbackQuery):
    try:
        page = int(q.data.split(":", 1)[1])
    except ValueError:
        page = 0
    await q.answer()
    await _show_ads(q.message, q.from_user.id, favorites=True, page=page, edit=True)


# --------------------------------------------------------- редагування оголошень

def _ad_photo_list(photos) -> list[str]:
    return list(photos or [])


def _delivery_keys_from_text(text: str | None) -> list[str]:
    """Відновлює ключі доставки зі збереженого тексту."""
    if not text:
        return []
    labels = [part.strip() for part in str(text).split(",") if part.strip()]
    keys = []
    for key, label in DELIVERY_OPTIONS:
        short = label.split(" ", 1)[1]
        if short in labels:
            keys.append(key)
    return keys


async def _ad_form_data(ad) -> dict:
    """Перетворює рядок БД у дані, з якими працює майстер/публікація."""
    photos = await get_ad_photos(int(ad["id"]))
    return {
        "user_id": ad["user_id"],
        "username": ad["contact_username"] or "",
        "full_name": "",
        "category_key": ad["category_key"],
        "subcategory": ad["subcategory"],
        "title": ad["title"],
        "description": ad["description"],
        "price_kind": ad["price_kind"],
        "price_value": ad["price_value"],
        "city": ad["city"],
        "delivery": [
            part.strip()
            for part in str(ad["delivery"] or "").split(",")
            if part.strip()
        ],
        "delivery_keys": _delivery_keys_from_text(ad["delivery"]),
        "photos": photos,
        "contact_mode": ad["contact_mode"],
        "contact_username": ad["contact_username"] or "",
        "chat_id": ad["chat_id"],
        "thread_id": ad["thread_id"],
        "auction": bool(ad["auction"]) if "auction" in ad.keys() else False,
        "start_price": ad["start_price"] if "start_price" in ad.keys() else None,
        "bid_step": ad["bid_step"] if "bid_step" in ad.keys() else None,
        "current_bid": ad["current_bid"] if "current_bid" in ad.keys() else None,
        "bid_count": ad["bid_count"] if "bid_count" in ad.keys() else 0,
        "auction_end_at": ad["auction_end_at"] if "auction_end_at" in ad.keys() else None,
        "current_bidder_name": ad["current_bidder_name"] if "current_bidder_name" in ad.keys() else "",
    }


async def _remove_group_messages(bot: Bot, ad) -> None:
    try:
        mids = json.loads(ad["group_message_ids"] or "[]")
    except Exception:
        mids = []
    for mid in mids:
        try:
            await bot.delete_message(ad["chat_id"], int(mid))
        except Exception:
            pass


async def _ad_edit_card(ad) -> tuple[str, InlineKeyboardMarkup]:
    data = await _ad_form_data(ad)
    photos = len(data.get("photos") or [])
    text = (
        f"✏️ <b>Редагування оголошення</b>\n\n"
        f"<b>{escape(ad['title'] or '')}</b>\n"
        f"💰 {price_text(ad['price_kind'], ad['price_value'])}\n"
        f"📍 {escape(ad['city'] or '—')}\n"
        f"{_ad_category_line(ad)}\n"
        f"🖼 Фото: {photos}\n"
        f"{_ad_dates(ad)}\n\n"
        "Натисніть поле, яке хочете змінити. "
        "Після зміни оголошення в групі оновиться автоматично."
    )
    return text, ad_edit_kb(int(ad["id"]))


async def _repost_ad(bot: Bot, ad_id: int) -> tuple[bool, str]:
    """Публікує оголошення в групі заново після редагування."""
    ad = await get_ad(ad_id)
    if not ad:
        return False, "Оголошення не знайдено."
    if not ad["chat_id"] or not ad["thread_id"]:
        return False, "Оголошення ще не опубліковане в групі."

    data = await _ad_form_data(ad)
    try:
        chat = await bot.get_chat(int(ad["chat_id"]))
    except Exception as e:
        logger.warning("repost get_chat failed: %s", e)
        return False, "Не можу знайти групу для публікації."

    await _remove_group_messages(bot, ad)
    try:
        message_ids = await _send_ad_post(
            bot, chat.id, int(ad["thread_id"]), data, ad_id
        )
    except Exception as e:
        logger.exception("repost failed: %s", e)
        return False, (
            "❌ Не вдалося оновити оголошення в групі. "
            "Перевірте права бота."
        )

    await update_ad_messages(ad_id, message_ids)
    return True, "✅ Зміни збережено. Оголошення в групі оновлено."


async def _show_edit_card(message: Message, ad_id: int, edit: bool = False):
    ad = await get_ad(ad_id)
    if not ad:
        await message.answer("Оголошення не знайдено.", reply_markup=main_menu())
        return
    text, markup = await _ad_edit_card(ad)
    if edit:
        try:
            await message.edit_text(text, reply_markup=markup,
                                    disable_web_page_preview=True)
            return
        except Exception:
            pass
    await message.answer(text, reply_markup=markup,
                         disable_web_page_preview=True)


async def _save_edit(message: Message, state: FSMContext, field: str, value,
                     success: str, bot: Bot = None):
    data = await state.get_data()
    ad_id = int(data.get("edit_ad_id") or 0)
    ad = await get_ad(ad_id)
    if not ad or ad["user_id"] != message.from_user.id:
        await state.clear()
        await message.answer("Це не ваше оголошення.", reply_markup=main_menu())
        return
    await update_ad_field(ad_id, field, value)
    ok, note = await _repost_ad(bot or message.bot, ad_id)
    await state.clear()
    await message.answer(note, disable_web_page_preview=True)
    await _show_edit_card(message, ad_id)


@router.callback_query(F.data.startswith("adedit:"))
async def ad_edit_start(q: CallbackQuery):
    try:
        ad_id = int(q.data.split(":", 1)[1])
    except ValueError:
        await q.answer("Помилка.", show_alert=True)
        return
    ad = await get_ad(ad_id)
    if not ad or ad["user_id"] != q.from_user.id:
        await q.answer("Це не ваше оголошення.", show_alert=True)
        return
    await q.answer()
    await _show_edit_card(q.message, ad_id)


@router.callback_query(F.data.startswith("adef:"))
async def ad_edit_field(q: CallbackQuery, state: FSMContext):
    try:
        _, raw_id, field = q.data.split(":")
        ad_id = int(raw_id)
    except (ValueError, IndexError):
        await q.answer("Помилка.", show_alert=True)
        return
    ad = await get_ad(ad_id)
    if not ad or ad["user_id"] != q.from_user.id:
        await q.answer("Це не ваше оголошення.", show_alert=True)
        return

    await state.set_data({"edit_ad_id": ad_id})
    await q.answer()

    if field == "title":
        await state.set_state(AdEditForm.title)
        await q.message.answer(
            "📦 <b>Нова назва</b>\n\n"
            f"Зараз: <b>{escape(ad['title'] or '')}</b>\n\n"
            "Напишіть нову назву (від 3 до 120 символів).",
            reply_markup=cancel_kb(),
        )
    elif field == "description":
        await state.set_state(AdEditForm.description)
        await q.message.answer(
            "📝 <b>Новий опис</b>\n\n"
            "Напишіть новий опис (від 10 до 2000 символів).",
            reply_markup=cancel_kb(),
        )
    elif field == "city":
        await state.set_state(AdEditForm.city)
        await q.message.answer(
            "📍 <b>Нове місто</b>\n\n"
            f"Зараз: {escape(ad['city'] or '—')}\n\n"
            "Напишіть назву міста.",
            reply_markup=cancel_kb(),
        )
    elif field == "price":
        await q.message.answer(
            "💰 <b>Нова ціна</b>\n\n"
            f"Зараз: {price_text(ad['price_kind'], ad['price_value'])}\n\n"
            "Оберіть варіант:",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="🔢 Вказати суму",
                            callback_data=f"adep:{ad_id}:fixed",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="🤝 Договірна",
                            callback_data=f"adep:{ad_id}:deal",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="🎁 Безкоштовно",
                            callback_data=f"adep:{ad_id}:free",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="⬅️ Назад", callback_data=f"adedit:{ad_id}"
                        )
                    ],
                ]
            ),
        )
    elif field == "delivery":
        await state.update_data(
            edit_delivery_keys=_delivery_keys_from_text(ad["delivery"])
        )
        await q.message.answer(
            "🚚 <b>Доставка</b>\n\n"
            "Натисніть варіант, щоб увімкнути або вимкнути його, "
            "потім «Готово».",
            reply_markup=_edit_delivery_kb(ad_id, _delivery_keys_from_text(ad["delivery"])),
        )
    elif field == "contact":
        await q.message.answer(
            "👤 <b>Контакт продавця</b>\n\n"
            "Оберіть, як покупці зможуть з вами зв'язатися:",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="👤 Мій Telegram-профіль",
                            callback_data=f"adec:{ad_id}:username",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="🔒 Через бота (приховати)",
                            callback_data=f"adec:{ad_id}:bot",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="⬅️ Назад", callback_data=f"adedit:{ad_id}"
                        )
                    ],
                ]
            ),
        )


def _edit_delivery_kb(ad_id: int, keys) -> InlineKeyboardMarkup:
    selected = set(keys or [])
    rows = []
    for key, label in DELIVERY_OPTIONS:
        mark = "✅ " if key in selected else "⬜ "
        rows.append(
            [
                InlineKeyboardButton(
                    text=mark + label, callback_data=f"aded:{ad_id}:{key}"
                )
            ]
        )
    rows.append(
        [
            InlineKeyboardButton(
                text="💾 Готово", callback_data=f"aded:{ad_id}:done"
            )
        ]
    )
    rows.append(
        [
            InlineKeyboardButton(
                text="⬅️ Назад", callback_data=f"adedit:{ad_id}"
            )
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("adep:"))
async def ad_edit_price_kind(q: CallbackQuery, state: FSMContext):
    try:
        _, raw_id, kind = q.data.split(":")
        ad_id = int(raw_id)
    except (ValueError, IndexError):
        await q.answer("Помилка.", show_alert=True)
        return
    ad = await get_ad(ad_id)
    if not ad or ad["user_id"] != q.from_user.id:
        await q.answer("Це не ваше оголошення.", show_alert=True)
        return
    await q.answer()

    if kind == "fixed":
        await state.set_data({"edit_ad_id": ad_id})
        await state.set_state(AdEditForm.price_value)
        await q.message.answer(
            "🔢 Введіть нову ціну числом, наприклад: 15000", reply_markup=cancel_kb()
        )
        return

    value = 0 if kind == "free" else None
    await update_ad_field(ad_id, "price_kind", kind)
    await update_ad_field(ad_id, "price_value", value)
    ok, note = await _repost_ad(q.bot, ad_id)
    await q.message.answer(note, disable_web_page_preview=True)
    await _show_edit_card(q.message, ad_id)


@router.callback_query(F.data.startswith("aded:"))
async def ad_edit_delivery(q: CallbackQuery, state: FSMContext):
    try:
        _, raw_id, key = q.data.split(":")
        ad_id = int(raw_id)
    except (ValueError, IndexError):
        await q.answer("Помилка.", show_alert=True)
        return
    ad = await get_ad(ad_id)
    if not ad or ad["user_id"] != q.from_user.id:
        await q.answer("Це не ваше оголошення.", show_alert=True)
        return

    data = await state.get_data()
    if data.get("edit_ad_id") != ad_id:
        await state.set_data({"edit_ad_id": ad_id})
        data = await state.get_data()
    keys = list(data.get("edit_delivery_keys") or
                _delivery_keys_from_text(ad["delivery"]))

    if key == "done":
        if not keys:
            await q.answer("Оберіть хоча б один варіант", show_alert=True)
            return
        labels = [
            dict(DELIVERY_OPTIONS)[k].split(" ", 1)[1]
            for k in keys if k in dict(DELIVERY_OPTIONS)
        ]
        await update_ad_field(ad_id, "delivery", ", ".join(labels))
        await state.clear()
        ok, note = await _repost_ad(q.bot, ad_id)
        await q.answer()
        await q.message.answer(note, disable_web_page_preview=True)
        await _show_edit_card(q.message, ad_id)
        return

    if key in keys:
        keys.remove(key)
    else:
        keys.append(key)
    await state.update_data(edit_delivery_keys=keys)
    await q.answer()
    try:
        await q.message.edit_reply_markup(
            reply_markup=_edit_delivery_kb(ad_id, keys)
        )
    except Exception:
        pass


@router.callback_query(F.data.startswith("adec:"))
async def ad_edit_contact(q: CallbackQuery, state: FSMContext):
    try:
        _, raw_id, mode = q.data.split(":")
        ad_id = int(raw_id)
    except (ValueError, IndexError):
        await q.answer("Помилка.", show_alert=True)
        return
    ad = await get_ad(ad_id)
    if not ad or ad["user_id"] != q.from_user.id:
        await q.answer("Це не ваше оголошення.", show_alert=True)
        return

    username = q.from_user.username or ""
    if mode == "username" and not username:
        await q.answer(
            "У вашому профілі немає @username. Оберіть «Через бота».",
            show_alert=True,
        )
        return

    await update_ad_field(ad_id, "contact_mode", mode)
    await update_ad_field(
        ad_id, "contact_username", username if mode == "username" else ""
    )
    await state.clear()
    ok, note = await _repost_ad(q.bot, ad_id)
    await q.answer()
    await q.message.answer(note, disable_web_page_preview=True)
    await _show_edit_card(q.message, ad_id)


@router.message(StateFilter(AdEditForm), Command("cancel"))
async def ad_edit_cancel_command(message: Message, state: FSMContext):
    data = await state.get_data()
    ad_id = int(data.get("edit_ad_id") or 0)
    await state.clear()
    await message.answer("❌ Редагування скасовано.", reply_markup=main_menu())
    if ad_id:
        await _show_edit_card(message, ad_id)


@router.message(
    StateFilter(AdEditForm), F.text.lower().in_({"скасувати", "стоп", "відміна"})
)
async def ad_edit_cancel_word(message: Message, state: FSMContext):
    await ad_edit_cancel_command(message, state)


@router.message(StateFilter(AdEditForm.title), F.text)
async def ad_edit_title(message: Message, state: FSMContext, bot: Bot):
    title = " ".join((message.text or "").split())
    if not title:
        await message.answer("Назва не може бути порожньою.")
        return
    await _save_edit(message, state, "title", title, "✅ Назву оновлено.", bot)


@router.message(StateFilter(AdEditForm.description), F.text)
async def ad_edit_description(message: Message, state: FSMContext, bot: Bot):
    description = (message.text or "").strip()
    if not description:
        await message.answer("Опис не може бути порожнім.")
        return
    await _save_edit(message, state, "description", description,
                     "✅ Опис оновлено.", bot)


@router.message(StateFilter(AdEditForm.city), F.text)
async def ad_edit_city(message: Message, state: FSMContext, bot: Bot):
    city = " ".join((message.text or "").split())
    if not city:
        await message.answer("Місто не може бути порожнім.")
        return
    await _save_edit(message, state, "city", city, "✅ Місто оновлено.", bot)


@router.message(StateFilter(AdEditForm.price_value), F.text)
async def ad_edit_price_value(message: Message, state: FSMContext, bot: Bot):
    raw = message.text.replace(" ", "").replace("грн", "").replace("₴", "").strip()
    if not raw.isdigit() or not (1 <= int(raw) <= 10 ** 9):
        await message.answer("Введіть ціну числом, напр. 15000.")
        return
    data = await state.get_data()
    ad_id = int(data.get("edit_ad_id") or 0)
    await update_ad_field(ad_id, "price_kind", "fixed")
    await update_ad_field(ad_id, "price_value", int(raw))
    ok, note = await _repost_ad(bot, ad_id)
    await state.clear()
    await message.answer(note, disable_web_page_preview=True)
    await _show_edit_card(message, ad_id)


@router.callback_query(F.data.startswith("ad:del:"))
async def ad_delete(q: CallbackQuery, bot: Bot):
    try:
        ad_id = int(q.data.split(":", 2)[2])
    except (IndexError, ValueError):
        await q.answer("Помилка.", show_alert=True)
        return

    ad = await get_ad(ad_id)
    if not ad or ad["user_id"] != q.from_user.id:
        await q.answer("Це не ваше оголошення.", show_alert=True)
        return

    try:
        mids = json.loads(ad["group_message_ids"] or "[]")
    except Exception:
        mids = []
    for mid in mids:
        try:
            await bot.delete_message(ad["chat_id"], int(mid))
        except Exception:
            pass

    await delete_ad(ad_id)
    await q.answer("🗑 Оголошення видалено")
    await _show_ads(q.message, q.from_user.id, favorites=False, edit=True)


@router.callback_query(F.data.startswith("fav:add:"))
async def fav_add(q: CallbackQuery):
    try:
        ad_id = int(q.data.split(":", 2)[2])
    except (IndexError, ValueError):
        await q.answer("Помилка.", show_alert=True)
        return
    if not await get_ad(ad_id):
        await q.answer("Оголошення не знайдено.", show_alert=True)
        return
    if await is_favorite(q.from_user.id, ad_id):
        await q.answer("Вже в обраному ❤️")
        return
    await add_favorite(q.from_user.id, ad_id)
    await q.answer("❤️ Додано в обране")


@router.callback_query(F.data.startswith("fav:del:"))
async def fav_del(q: CallbackQuery):
    try:
        ad_id = int(q.data.split(":", 2)[2])
    except (IndexError, ValueError):
        await q.answer("Помилка.", show_alert=True)
        return
    await remove_favorite(q.from_user.id, ad_id)
    await q.answer("Прибрано з обраного")
    await _show_ads(q.message, q.from_user.id, favorites=True, edit=True)


@router.callback_query(F.data == "menu:new")
async def menu_new(q: CallbackQuery, state: FSMContext):
    await q.answer()
    uid = q.from_user.id
    draft = await get_draft(uid)
    if draft:
        await q.message.answer(
            "У вас є незавершена чернетка. Продовжити її чи почати нове оголошення?",
            reply_markup=draft_kb(),
        )
        return
    # q.from_user — це реальна людина, q.message.from_user — бот.
    await _start_new(q.message, state, user=q.from_user)


@router.callback_query(F.data == "draft:new")
async def draft_new(q: CallbackQuery, state: FSMContext):
    await q.answer()
    await delete_draft(q.from_user.id)
    await _start_new(q.message, state, user=q.from_user)


@router.callback_query(F.data == "draft:continue")
async def draft_continue(q: CallbackQuery, state: FSMContext):
    await q.answer()
    draft = await get_draft(q.from_user.id)
    if not draft:
        await q.message.answer(
            "Чернетку не знайдено. Оберіть дію:", reply_markup=main_menu()
        )
        return
    await state.set_data(draft["data"])
    await _prompt_step(q.message, state, draft["step"])


@router.callback_query(F.data.startswith("cat:"))
async def choose_category(q: CallbackQuery, state: FSMContext):
    await q.answer()
    data = await state.get_data()
    if not data.get("user_id"):
        await q.message.answer("Спочатку натисніть /start")
        return
    cat = q.data.split(":", 1)[1]
    await state.update_data(category_key=cat)
    await _ask_subcategory_or_photos(q.message, state)


@router.callback_query(F.data.startswith("sub:"))
async def choose_subcategory(q: CallbackQuery, state: FSMContext):
    await q.answer()
    data = await state.get_data()
    cat = data.get("category_key")
    try:
        index = int(q.data.split(":", 1)[1])
        title = subcategories(cat)[index]
    except (ValueError, IndexError):
        await q.message.answer("Не вдалося обрати підкатегорію.")
        return
    await state.update_data(subcategory=title)
    await _ask_photos(q.message, state)


@router.callback_query(F.data == "photos:clear")
async def photos_clear(q: CallbackQuery, state: FSMContext):
    await q.answer("Очищено")
    await state.update_data(photos=[])
    await q.message.answer("Фото очищено. Надішліть нові.", reply_markup=photos_kb(0))


@router.callback_query(F.data == "photos:done")
async def photos_done(q: CallbackQuery, state: FSMContext):
    await q.answer()
    # Фото необов'язкові: «Далі» завжди веде до наступного кроку,
    # навіть якщо користувач не додав жодного фото.
    data = await state.get_data()
    if data.get("_edit"):
        # Редагування фото з попереднього перегляду — повертаємось туди ж.
        await state.update_data(_edit=False)
        await _show_preview(q.message, state)
        return
    await _ask_title(q.message, state)


@router.callback_query(F.data.startswith("price:"))
async def choose_price(q: CallbackQuery, state: FSMContext):
    await q.answer()
    kind = q.data.split(":", 1)[1]
    if kind == "fixed":
        await state.set_state(AdForm.price_value)
        await state.update_data(price_kind="fixed")
        await _persist(state)
        await q.message.answer(
            "Введіть ціну числом у гривнях (напр. 15000):",
            reply_markup=cancel_kb(),
        )
        return
    await state.update_data(price_kind=kind, price_value=None)
    data = await state.get_data()
    if data.get("_edit"):
        await state.update_data(_edit=False)
        await _show_preview(q.message, state)
    else:
        await _ask_city(q.message, state)


@router.callback_query(F.data.startswith("deliv:"))
async def choose_delivery(q: CallbackQuery, state: FSMContext):
    action = q.data.split(":", 1)[1]
    data = await state.get_data()
    keys = list(data.get("delivery_keys") or [])
    if action == "done":
        if not keys:
            await q.answer("Оберіть хоча б один варіант", show_alert=True)
            return
        await q.answer()
        await state.update_data(
            delivery=[delivery_label(keys)], delivery_keys=keys
        )
        if data.get("_edit"):
            await state.update_data(_edit=False)
            await _show_preview(q.message, state)
        else:
            await _ask_contact(q.message, state)
        return

    if action in keys:
        keys.remove(action)
    else:
        keys.append(action)
    await state.update_data(delivery_keys=keys)
    await q.answer()
    await q.message.edit_reply_markup(reply_markup=delivery_kb(keys))


@router.callback_query(F.data.startswith("contact:"))
async def choose_contact(q: CallbackQuery, state: FSMContext):
    await q.answer()
    mode = q.data.split(":", 1)[1]
    data = await state.get_data()
    username = data.get("username") or ""
    if mode == "username" and not username:
        await q.answer(
            "У вашому профілі немає @username. Оберіть «Через бота».",
            show_alert=True,
        )
        return
    await state.update_data(
        contact_mode=mode,
        contact_username=username if mode == "username" else "",
        _edit=False,
    )
    await _show_preview(q.message, state)


@router.callback_query(F.data == "preview:show")
async def preview_show(q: CallbackQuery, state: FSMContext):
    await q.answer()
    await _show_preview(q.message, state)


@router.callback_query(F.data == "preview:edit")
async def preview_edit(q: CallbackQuery):
    await q.answer()
    await q.message.answer("Що змінити?", reply_markup=edit_fields_kb())


@router.callback_query(F.data.startswith("edit:"))
async def edit_field(q: CallbackQuery, state: FSMContext):
    await q.answer()
    field = q.data.split(":", 1)[1]
    await state.update_data(_edit=True)
    if field == "title":
        await _ask_title(q.message, state)
    elif field == "description":
        await _ask_description(q.message, state)
    elif field == "price":
        await _ask_price(q.message, state)
    elif field == "city":
        await _ask_city(q.message, state)
    elif field == "delivery":
        await _ask_delivery(q.message, state)
    elif field == "contact":
        await _ask_contact(q.message, state)
    elif field == "photos":
        await _ask_photos(q.message, state)


@router.callback_query(F.data == "wizard:back")
async def wizard_back(q: CallbackQuery, state: FSMContext):
    await q.answer()
    data = await state.get_data()
    step = ((await state.get_state()) or "").split(":")[-1]
    prev = {
        "subcategory": "category",
        "photos": "subcategory" if subcategories(data.get("category_key")) else "category",
        "title": "photos",
        "description": "title",
        "price": "description",
        "price_value": "price",
        "city": "price",
        "delivery": "city",
        "contact": "delivery",
        "preview": "contact",
    }.get(step, "category")
    await _prompt_step(q.message, state, prev)


@router.callback_query(F.data == "wizard:cancel")
async def wizard_cancel(q: CallbackQuery, state: FSMContext):
    await q.answer("Скасовано")
    await state.clear()
    await delete_draft(q.from_user.id)
    await q.message.answer("❌ Створення скасовано.", reply_markup=main_menu())


@router.callback_query(F.data.startswith("ad:contact:"))
async def ad_contact(q: CallbackQuery):
    """Стара кнопка (callback) — перетворюємо її на посилання в бота."""
    raw = q.data.split(":", 2)[2]
    if not raw.isdigit():
        await q.answer("Помилка.", show_alert=True)
        return
    ad_id = int(raw)
    ad = await get_ad(ad_id)
    if not ad or ad["status"] != "active":
        await q.answer("Оголошення вже неактивне.", show_alert=True)
        return
    if (ad["contact_mode"] or "") != "bot":
        uname = ad["contact_username"] or ""
        await q.answer(
            f"Продавець: @{uname}" if uname else "Контакт недоступний",
            show_alert=True,
        )
        return
    if not bot_username:
        await q.answer("Бот ще не готовий, спробуйте пізніше.", show_alert=True)
        return

    url = f"https://t.me/{bot_username}?start=contact_{ad_id}"
    try:
        await q.message.edit_reply_markup(
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="💬 Написати через бота", url=url
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="❤️ В обране", callback_data=f"fav:add:{ad_id}"
                        )
                    ],
                ]
            )
        )
        await q.answer(
            "Натисніть кнопку «💬 Написати через бота» ще раз."
        )
    except Exception:
        await q.answer(
            f"Відкрийте бота @{bot_username} і натисніть /start",
            show_alert=True,
        )


@router.callback_query(F.data.startswith("relay:"))
async def relay_reply(q: CallbackQuery, state: FSMContext):
    """Кнопка «Відповісти» у приватному чаті бота."""
    try:
        _, raw_ad, raw_to = q.data.split(":", 2)
        ad_id, to_id = int(raw_ad), int(raw_to)
    except (ValueError, IndexError):
        await q.answer("Помилка.", show_alert=True)
        return

    ad = await get_ad(ad_id)
    if not ad or ad["status"] != "active":
        await q.answer("Оголошення вже неактивне.", show_alert=True)
        return

    seller_id = int(ad["user_id"])
    if q.from_user.id == seller_id:
        recipient = to_id
        if recipient == seller_id:
            await q.answer("Не можна відповісти собі.", show_alert=True)
            return
        role = "seller"
        prompt = (
            "✏️ <b>Відповідь покупцю</b>\n\n"
            f"Оголошення: <b>{escape(ad['title'] or '')}</b>\n\n"
            "Напишіть відповідь одним текстом.\n"
            "Натисніть /cancel, щоб скасувати."
        )
    else:
        recipient = seller_id
        role = "buyer"
        prompt = _contact_prompt(ad)

    await state.set_state(ContactForm.compose)
    await state.set_data(
        {
            "contact_ad_id": ad_id,
            "contact_to": recipient,
            "contact_role": role,
        }
    )
    await q.answer()
    await q.message.answer(prompt, reply_markup=cancel_kb())


@router.message(StateFilter(AdForm), Command("cancel"))
async def cancel_command(message: Message, state: FSMContext):
    await state.clear()
    await delete_draft(message.from_user.id)
    await message.answer("❌ Скасовано.", reply_markup=main_menu())


@router.message(StateFilter(AdForm), F.text.lower().in_({"скасувати", "стоп", "відміна"}))
async def cancel_word(message: Message, state: FSMContext):
    await state.clear()
    await delete_draft(message.from_user.id)
    await message.answer("❌ Скасовано.", reply_markup=main_menu())


@router.message(StateFilter(ContactForm), Command("cancel"))
async def contact_cancel_command(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Скасовано.", reply_markup=main_menu())


@router.message(
    StateFilter(ContactForm), F.text.lower().in_({"скасувати", "стоп", "відміна"})
)
async def contact_cancel_word(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Скасовано.", reply_markup=main_menu())


@router.message(StateFilter(ContactForm.compose), F.text)
async def contact_message_input(message: Message, state: FSMContext, bot: Bot):
    """Пересилає повідомлення покупця продавцю або відповідь назад."""
    data = await state.get_data()
    ad_id = data.get("contact_ad_id")
    to_id = data.get("contact_to")
    role = data.get("contact_role") or "buyer"
    text = (message.text or "").strip()

    ad = await get_ad(int(ad_id)) if ad_id else None
    if not ad:
        await state.clear()
        await message.answer(
            "❌ Оголошення не знайдено. Можливо, його вже видалили.",
            reply_markup=main_menu(),
        )
        return
    if ad["status"] != "active":
        await state.clear()
        await message.answer(
            "❌ Оголошення вже неактивне.", reply_markup=main_menu()
        )
        return
    if not text:
        return
    if len(text) > 3500:
        await message.answer(
            "❌ Повідомлення задовге (максимум 3500 символів)."
        )
        return

    seller_id = int(ad["user_id"])
    if role == "seller":
        if message.from_user.id != seller_id:
            await state.clear()
            await message.answer(
                "❌ Ви не можете відповідати від імені продавця.",
                reply_markup=main_menu(),
            )
            return
        recipient = int(to_id) if to_id else 0
        if not recipient or recipient == seller_id:
            await state.clear()
            await message.answer(
                "❌ Не знаю, кому відповісти.", reply_markup=main_menu()
            )
            return
        body = (
            "💬 <b>Відповідь продавця</b>\n\n"
            f"Оголошення: <b>{escape(ad['title'] or '')}</b>\n\n"
            f"{escape(text)}"
        )
        keyboard = _reply_kb(int(ad["id"]), seller_id, for_seller=False)
        ok_text = "✅ Відповідь надіслано покупцю."
        fail_text = (
            "❌ Не вдалося доставити відповідь. "
            "Можливо, покупець заблокував бота."
        )
    else:
        recipient = seller_id
        body = (
            "💬 <b>Нове повідомлення від покупця</b>\n\n"
            f"Оголошення: <b>{escape(ad['title'] or '')}</b>\n"
            f"Від: {_user_label(message.from_user)}\n\n"
            f"{escape(text)}"
        )
        keyboard = _reply_kb(int(ad["id"]), message.from_user.id, for_seller=True)
        ok_text = "✅ Повідомлення надіслано продавцю. Відповідь прийде сюди."
        fail_text = (
            "❌ Не вдалося доставити повідомлення. "
            "Можливо, продавець заблокував бота."
        )

    try:
        await bot.send_message(recipient, body, reply_markup=keyboard)
    except Exception as e:
        logger.warning(
            "contact relay failed %s -> %s: %s",
            message.from_user.id, recipient, e,
        )
        await state.clear()
        await message.answer(fail_text, reply_markup=main_menu())
        return

    await state.clear()
    await message.answer(ok_text, reply_markup=main_menu())


@router.message(StateFilter(BidForm), Command("cancel"))
async def bid_cancel_command(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Скасовано.", reply_markup=main_menu())


@router.message(StateFilter(BidForm), F.text.lower().in_({"скасувати", "стоп", "відміна"}))
async def bid_cancel_word(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Скасовано.", reply_markup=main_menu())


@router.message(StateFilter(SearchForm), Command("cancel"))
async def search_cancel_command(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Пошук скасовано.", reply_markup=main_menu())


@router.message(
    StateFilter(SearchForm), F.text.lower().in_({"скасувати", "стоп", "відміна"})
)
async def search_cancel_word(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("❌ Пошук скасовано.", reply_markup=main_menu())


@router.message(StateFilter(SearchForm.query), F.text)
async def search_input(message: Message, state: FSMContext):
    query = (message.text or "").strip()
    if len(query) < 2:
        await message.answer("Введіть хоча б 2 символи для пошуку.")
        return

    await state.clear()
    ads = await search_ads(query)
    if not ads:
        await message.answer(
            f"🔎 За запитом «{escape(query)}» нічого не знайдено.\n\n"
            "Спробуйте інше слово або перегляньте категорії.",
            reply_markup=main_menu(),
        )
        return

    lines = [
        f"🔎 <b>Результати за запитом «{escape(query)}»</b>",
        "",
    ]
    rows = []
    for index, ad in enumerate(ads, 1):
        price = price_text(ad["price_kind"], ad["price_value"])
        city = escape(ad["city"] or "")
        line = f"{index}. <b>{escape(ad['title'] or '')}</b> — {price}"
        if city:
            line += f" — {city}"
        lines.append(line)

        row = []
        link = _ad_public_link(ad["chat_id"], ad["group_message_ids"])
        if link:
            row.append(InlineKeyboardButton(text=f"🔗 №{index}", url=link))
        row.append(
            InlineKeyboardButton(
                text=f"❤️ №{index}", callback_data=f"fav:add:{ad['id']}"
            )
        )
        rows.append(row)

    rows.append(
        [InlineKeyboardButton(text="🏠 Головне меню", callback_data="menu:home")]
    )
    await message.answer(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        disable_web_page_preview=True,
    )


UA_CITIES = {
    "київ", "киев", "львів", "львов", "харків", "харьков", "одеса", "одесса",
    "дніпро", "днепр", "запоріжжя", "запорожье", "вінниця", "винница",
    "полтава", "черкаси", "черкассы", "чернігів", "чернигов", "житомир",
    "рівне", "ровно", "луцьк", "луцк", "тернопіль", "тернополь", "хмельницький",
    "хмельницкий", "івано-франківськ", "ивано-франковск", "ужгород", "чернівці",
    "черновцы", "миколаїв", "николаев", "херсон", "суми", "кропивницький",
    "кременчук", "ужгород", "мукачево", "бердичів", "біла церква", "бровари",
}


def _quick_parse_ad(text: str) -> dict:
    """Пробує витягнути назву/ціну/місто/опис з одного повідомлення."""
    raw = (text or "").strip()
    result = {"title": "", "description": "", "price_kind": None,
              "price_value": None, "city": None}
    if not raw:
        return result

    # Ціна: "2000 грн", "2 000", "2к", "договірна", "безкоштовно"
    lower = raw.lower()
    if "безкоштов" in lower or "безплат" in lower:
        result["price_kind"] = "free"
        result["price_value"] = 0
    elif "договір" in lower or "торг" in lower and not any(ch.isdigit() for ch in lower):
        result["price_kind"] = "deal"
        result["price_value"] = None
    else:
        m = re.search(r"(?<!\d)(\d[\d\s]{0,9})(?:\s*(?:грн|uah|₴|гривень|гривні))", lower)
        if not m:
            m = re.search(r"(?<!\d)(\d+(?:[.,]\d+)?)\s*(?:к|k|тис)\b", lower)
            if m:
                num = float(m.group(1).replace(",", "."))
                result["price_kind"] = "fixed"
                result["price_value"] = int(num * 1000)
        if m and result["price_kind"] is None:
            val = int(re.sub(r"\s+", "", m.group(1)))
            if 1 <= val <= 10**9:
                result["price_kind"] = "fixed"
                result["price_value"] = val

    # Місто: шукаємо відоме місто або шаблон "м. Львів / місто Львів"
    m_city = re.search(r"(?:\bм\.?\s+|\bмісто\s+)([А-ЯІЇЄҐA-Za-zа-яіїєґ'’\-]{2,30})", raw, re.IGNORECASE)
    if m_city:
        result["city"] = m_city.group(1).strip().capitalize()
    else:
        for token in re.findall(r"[А-ЯІЇЄҐа-яіїєґA-Za-z'’\-]{2,30}", lower):
            if token in UA_CITIES:
                # зберігаємо оригінальний регістр з тексту
                mm = re.search(rf"\b({re.escape(token)})\b", raw, re.IGNORECASE)
                if mm:
                    result["city"] = mm.group(1).strip().capitalize()
                break

    # Опис: якщо є кілька рядків/речень — перший рядок як назва, решта як опис
    lines = [l.strip() for l in raw.replace("\r", "\n").split("\n") if l.strip()]
    if len(lines) >= 2:
        result["title"] = lines[0]
        result["description"] = "\n".join(lines[1:]).strip()
    else:
        # пробуємо розділити по комах/крапках: перша частина — назва
        parts = [p.strip() for p in re.split(r"[,.]\s+", raw) if p.strip()]
        if len(parts) >= 3:
            # якщо остання частина схожа на місто/ціну — не беремо в назву
            desc_parts = []
            title_parts = []
            for i, p in enumerate(parts):
                pl = p.lower()
                is_price = bool(re.search(r"\d", pl) and ("грн" in pl or "uah" in pl or "₴" in pl or "тис" in pl or re.fullmatch(r"[\d\s]+", pl)))
                is_city = pl in UA_CITIES or pl.startswith("м.") or pl.startswith("м ")
                if i == 0:
                    title_parts.append(p)
                elif is_price or is_city:
                    continue
                else:
                    desc_parts.append(p)
            result["title"] = " ".join(title_parts).strip() or parts[0]
            if desc_parts:
                result["description"] = ", ".join(desc_parts).strip()
        else:
            result["title"] = raw

    # Якщо назва порожня — беремо весь текст
    result["title"] = (result["title"] or raw).strip()
    # Не даємо назві бути занадто довгою в одному рядку — але не обрізаємо жорстко
    return result


async def _after_field(message: Message, state: FSMContext, next_step: str):
    data = await state.get_data()
    if data.get("_edit"):
        await state.update_data(_edit=False)
        await _show_preview(message, state)
        return

    # Якщо користувач уже дав дані одним повідомленням — пропускаємо зайві кроки.
    while True:
        if next_step == "description" and data.get("description"):
            next_step = "price"
            continue
        if next_step == "price" and data.get("price_kind"):
            if data.get("category_key") == "аукціон":
                if data.get("start_price") and not data.get("bid_step"):
                    next_step = "auction_step"
                elif data.get("start_price") and data.get("bid_step") and not data.get("auction_end_at"):
                    next_step = "auction_duration"
                elif data.get("start_price") and data.get("bid_step") and data.get("auction_end_at"):
                    next_step = "city"
                else:
                    next_step = "auction_start"
            else:
                next_step = "city"
            continue
        if next_step in ("auction_start", "auction_step", "auction_duration"):
            if data.get("category_key") != "аукціон":
                next_step = "city"
                continue
        if next_step == "city" and data.get("city"):
            next_step = "delivery"
            continue
        break
    await _prompt_step(message, state, next_step)


@router.message(StateFilter(AdForm.photos), F.photo)
async def photo_input(message: Message, state: FSMContext):
    data = await state.get_data()
    photos = list(data.get("photos") or [])
    if len(photos) >= MAX_PHOTOS:
        await message.answer(
            f"Максимум {MAX_PHOTOS} фото. Натисніть ✅ Далі.",
            reply_markup=photos_kb(len(photos)),
        )
        return
    photos.append(message.photo[-1].file_id)
    await state.update_data(photos=photos)
    await _persist(state)
    if len(photos) == 1:
        await message.answer(
            f"📸 Додано 1/{MAX_PHOTOS}. Надішліть ще або натисніть ✅ Далі.",
            reply_markup=photos_kb(len(photos)),
        )


@router.message(StateFilter(AdForm.photos))
async def photo_not_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    await message.answer(
        "📸 На цьому кроці надішліть фото (або натисніть ✅ Далі / ❌ Скасувати).",
        reply_markup=photos_kb(len(data.get("photos") or [])),
    )


@router.message(StateFilter(AdForm.title), F.text)
async def title_input(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    if not raw:
        await message.answer("Напишіть назву товару.")
        return

    parsed = _quick_parse_ad(raw)
    data = await state.get_data()
    is_auction = data.get("category_key") == "аукціон"
    updates = {"title": parsed["title"] or " ".join(raw.split())}
    # Якщо користувач одразу написав ціну/місто/опис — підставляємо.
    if parsed["price_kind"] and not data.get("price_kind"):
        if is_auction and parsed["price_kind"] == "fixed" and parsed["price_value"]:
            updates["auction"] = True
            updates["price_kind"] = "fixed"
            updates["price_value"] = parsed["price_value"]
            updates["start_price"] = parsed["price_value"]
            updates["current_bid"] = None
            updates["bid_count"] = 0
        elif not is_auction:
            updates["price_kind"] = parsed["price_kind"]
            updates["price_value"] = parsed["price_value"]
    if parsed["city"] and not data.get("city"):
        updates["city"] = parsed["city"]
    if parsed["description"]:
        updates["description"] = parsed["description"]
    await state.update_data(**updates)

    # Якщо вже є опис (вставили з одного повідомлення) — не питаємо вдруге.
    new_data = await state.get_data()
    if new_data.get("description"):
        await _after_field(message, state, "price")
    else:
        await _after_field(message, state, "description")


@router.message(StateFilter(AdForm.description), F.text)
async def description_input(message: Message, state: FSMContext):
    description = (message.text or "").strip()
    if not description:
        await message.answer("Напишіть опис товару (можна коротко).")
        return
    await state.update_data(description=description)
    await _after_field(message, state, "price")


@router.message(StateFilter(AdForm.price_value), F.text)
async def price_value_input(message: Message, state: FSMContext):
    raw = (message.text or "").replace(" ", "").replace("грн", "").replace("₴", "").strip()
    if not raw.isdigit() or not (1 <= int(raw) <= 10 ** 9):
        await message.answer("Введіть ціну числом, напр. 15000.")
        return
    await state.update_data(price_kind="fixed", price_value=int(raw))
    data = await state.get_data()
    next_step = "auction_start" if data.get("category_key") == "аукціон" else "city"
    await _after_field(message, state, next_step)


@router.message(StateFilter(AdForm.auction_start), F.text)
async def auction_start_input(message: Message, state: FSMContext):
    raw = (message.text or "").replace(" ", "").replace("грн", "").replace("₴", "").strip()
    if not raw.isdigit() or not (1 <= int(raw) <= 10 ** 9):
        await message.answer("Введіть стартову ціну числом, напр. 500.")
        return
    value = int(raw)
    await state.update_data(
        auction=True, price_kind="fixed", price_value=value,
        start_price=value, current_bid=None, bid_count=0,
    )
    await _after_field(message, state, "auction_step")


@router.message(StateFilter(AdForm.auction_step), F.text)
async def auction_step_input(message: Message, state: FSMContext):
    raw = (message.text or "").replace(" ", "").replace("грн", "").replace("₴", "").strip()
    if not raw.isdigit() or not (1 <= int(raw) <= 10 ** 9):
        await message.answer("Введіть крок ставки числом, напр. 50.")
        return
    await state.update_data(bid_step=int(raw))
    await _after_field(message, state, "auction_duration")


@router.callback_query(StateFilter(AdForm.auction_duration), F.data.startswith("auc_dur:"))
async def auction_duration_pick(q: CallbackQuery, state: FSMContext):
    key = q.data.split(":", 1)[1]
    hours_map = {"12h": 12, "1d": 24, "3d": 72, "7d": 168}
    hours = hours_map.get(key)
    if not hours:
        await q.answer("Невідомий варіант", show_alert=True)
        return
    end_at = (datetime.now() + timedelta(hours=hours)).isoformat(timespec="seconds")
    await state.update_data(auction_end_at=end_at, auction_duration_hours=hours)
    await q.answer()
    await _after_field(q.message, state, "city")


@router.message(StateFilter(AdForm.city), F.text)
async def city_input(message: Message, state: FSMContext):
    city = " ".join((message.text or "").split())
    if not city:
        await message.answer("Напишіть назву міста.")
        return
    await state.update_data(city=city)
    await _after_field(message, state, "delivery")


# ---------------------------------------------------------------- публікація

async def _notify_subscribers(bot: Bot, ad_id: int, data: dict,
                              chat, message_ids) -> None:
    """Пише в приват усім, хто стежить за категорією (крім продавця)."""
    category = data.get("category_key")
    if not category:
        return
    subscribers = await get_subscribers(category)
    if not subscribers:
        return

    seller_id = int(data.get("user_id") or 0)
    link = _ad_link(chat, message_ids[0])
    title = escape(data.get("title") or "")
    price = price_text(data.get("price_kind"), data.get("price_value"))
    city = escape(data.get("city") or "")
    category_title = CATEGORY_TITLE.get(category, category)

    text = (
        f"🔔 <b>Нове оголошення</b> у категорії «{category_title}»\n\n"
        f"<b>{title}</b>\n"
        f"💰 {price}\n"
        f"📍 {city}"
    )
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🔗 Відкрити", url=link)],
            [
                InlineKeyboardButton(
                    text="❤️ В обране", callback_data=f"fav:add:{ad_id}"
                )
            ],
        ]
    )

    for user_id in subscribers:
        if user_id == seller_id:
            continue
        try:
            await bot.send_message(
                user_id, text, reply_markup=markup,
                disable_web_page_preview=True,
            )
        except Exception as e:
            logger.warning("notify subscriber %s failed: %s", user_id, e)


async def _send_ad_post(bot: Bot, chat_id: int, thread_id: int, data: dict,
                        ad_id: int) -> list[int]:
    """Надсилає оголошення в гілку групи. Повертає id повідомлень."""
    username = data.get("username") or ""
    contact_url = (
        f"https://t.me/{username}"
        if data.get("contact_mode") == "username" and username
        else None
    )
    is_auction = str(data.get("category_key") or "") == "аукціон" or bool(data.get("auction"))
    markup = ad_contact_kb(ad_id, contact_url, is_auction=is_auction)

    full_text = build_ad_text(data)
    photos = data.get("photos") or []
    message_ids: list[int] = []

    if not photos:
        msg = await bot.send_message(
            chat_id, full_text, reply_markup=markup, message_thread_id=thread_id
        )
        message_ids.append(msg.message_id)
    elif len(photos) == 1:
        caption = full_text if len(full_text) <= 1024 else build_short_caption(data)
        msg = await bot.send_photo(
            chat_id,
            photo=photos[0],
            caption=caption,
            reply_markup=markup,
            message_thread_id=thread_id,
        )
        message_ids.append(msg.message_id)
        if len(full_text) > 1024:
            extra = await bot.send_message(
                chat_id, full_text, message_thread_id=thread_id
            )
            message_ids.append(extra.message_id)
    else:
        caption = full_text if len(full_text) <= 1024 else build_short_caption(data)
        media = [
            InputMediaPhoto(media=file_id, parse_mode="HTML") for file_id in photos
        ]
        media[0] = InputMediaPhoto(
            media=photos[0], caption=caption, parse_mode="HTML"
        )
        sent = await bot.send_media_group(
            chat_id, media=media, message_thread_id=thread_id
        )
        message_ids.extend(m.message_id for m in sent)
        if len(full_text) > 1024:
            extra = await bot.send_message(
                chat_id, full_text, message_thread_id=thread_id
            )
            message_ids.append(extra.message_id)
        btn = await bot.send_message(
            chat_id,
            "💬 Зв'язатися з продавцем:",
            reply_markup=markup,
            message_thread_id=thread_id,
        )
        message_ids.append(btn.message_id)
    return message_ids


@router.callback_query(F.data == "preview:publish")
async def publish_ad(q: CallbackQuery, state: FSMContext, bot: Bot):
    # Захист від подвійного/потрійного натискання кнопки "Опублікувати".
    user_id = q.from_user.id
    if user_id in _publishing_users:
        await q.answer("⏳ Оголошення вже публікується, зачекайте кілька секунд…", show_alert=True)
        return

    data = await state.get_data()
    if not data.get("title") or not data.get("city"):
        await q.answer()
        await q.message.answer("Не вистачає даних. Заповніть оголошення ще раз.")
        return

    cat = data.get("category_key")
    chat_ref = data.get("chat_id") or GROUP_CHAT_ID
    if not chat_ref:
        await q.answer()
        await q.message.answer(
            "❌ Не налаштована група для публікації (GROUP_CHAT_ID)."
        )
        return

    _publishing_users.add(user_id)
    try:
        await q.answer("Публікую…")
        # Прибираємо кнопки з попереднього перегляду, щоб не було повторного кліку.
        try:
            await q.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass

        try:
            chat = await bot.get_chat(chat_ref)
        except Exception as e:
            logger.warning("get_chat failed: %s", e)
            await q.message.answer("❌ Не можу знайти групу для публікації.")
            return

        thread_id = data.get("thread_id")
        if not thread_id:
            topic = await find_topic_for_category(chat.id, cat)
            if topic:
                thread_id = topic["thread_id"]
            else:
                for hard_thread_id, hard_cat in (HARDCODED_TOPICS or {}).items():
                    if str(hard_cat).lower() == str(cat).lower():
                        thread_id = int(hard_thread_id)
                        break
            if not thread_id:
                await q.message.answer(
                    "❌ Для цієї категорії не знайдено тему в групі.\n"
                    "Адміністратор має налаштувати гілки: /scan → підказка."
                )
                return

        # Ліміт: не більше N оголошень на день в одній гілці.
        posted_today = await count_user_ads_in_thread_today(q.from_user.id, chat.id, int(thread_id))
        if posted_today >= MAX_ADS_PER_THREAD_PER_DAY:
            await q.message.answer(
                "⚠️ <b>Ліміт на сьогодні вичерпано</b>\n\n"
                f"В одній гілці можна опублікувати не більше <b>{MAX_ADS_PER_THREAD_PER_DAY}</b> оголошень на день.\n"
                f"Сьогодні ви вже опублікували: <b>{posted_today}</b>.\n\n"
                "Спробуйте завтра або опублікуйте в іншій відповідній гілці.",
                reply_markup=main_menu(),
            )
            return

        # Антиспам пауза між публікаціями.
        last_pub = await get_last_user_publish_time(q.from_user.id)
        if last_pub:
            passed = (datetime.now() - last_pub).total_seconds()
            if passed < PUBLISH_COOLDOWN_SECONDS:
                wait_left = int(PUBLISH_COOLDOWN_SECONDS - passed)
                mins = wait_left // 60
                secs = wait_left % 60
                if mins > 0:
                    wait_text = f"{mins} хв {secs} с"
                else:
                    wait_text = f"{secs} с"
                await q.message.answer(
                    "⏳ <b>Зачекайте трохи перед наступною публікацією</b>\n\n"
                    f"Щоб не було спаму, між оголошеннями є пауза {PUBLISH_COOLDOWN_SECONDS} сек.\n"
                    f"Спробуйте знову через: <b>{wait_text}</b>.",
                    reply_markup=main_menu(),
                )
                return

        ad_id = await create_ad(data)

        try:
            message_ids = await _send_ad_post(
                bot, chat.id, thread_id, data, ad_id
            )
        except Exception as e:
            logger.exception("publish failed: %s", e)
            await delete_ad(ad_id)
            await q.message.answer(
                "❌ Не вдалося опублікувати. Перевірте, що бот адмін групи "
                "і має право писати в цю тему.",
                reply_markup=main_menu(),
            )
            return

        await mark_ad_published(ad_id, chat.id, thread_id, message_ids)

        try:
            await _notify_subscribers(bot, ad_id, data, chat, message_ids)
        except Exception as e:
            logger.warning("notify subscribers failed: %s", e)

        prompt = prompts.pop((chat.id, thread_id), None)
        if prompt:
            try:
                await bot.delete_message(chat.id, prompt["message_id"])
            except Exception:
                pass

        link = _ad_link(chat, message_ids[0])
        await state.clear()
        await delete_draft(q.from_user.id)
        await q.message.answer(
            f"✅ <b>Оголошення опубліковано!</b>\n\n"
            f"Категорія: {CATEGORY_TITLE.get(cat, cat)}\n"
            f"<a href=\"{link}\">Відкрити в групі</a>\n\n"
            f"Ліміт: до {MAX_ADS_PER_THREAD_PER_DAY} оголошень на день в одній гілці.",
            reply_markup=main_menu(),
            disable_web_page_preview=True,
        )
    finally:
        _publishing_users.discard(user_id)


# ===========================================================================
# 9. ГРУПА: ГІЛКИ, МОДЕРАЦІЯ, КОМАНДИ
# ===========================================================================

TOPIC_MAP: dict[int, str] = dict(HARDCODED_TOPICS)

IGNORED_TOPIC_CATEGORIES = {
    "правила", "загальне", "спілкування", "флуд", "offtop", "general",
}

# Групи, яким уже показали chat_id під час налаштування (щоб не спамити).
_setup_notified: set[int] = set()
# Захист від подвійного натискання "Опублікувати".
_publishing_users: set[int] = set()


async def _save_topic(chat_id: int, thread_id: int, name: str = "",
                      category_key=None, keep_existing: bool = True):
    """Зберігає одну гілку, не втрачаючи інші."""
    rows = await get_topics(chat_id)
    data: dict[int, dict] = {}
    for r in rows:
        tid = int(r["thread_id"])
        data[tid] = {
            "thread_id": tid,
            "name": r["name"],
            "category_key": r["category_key"],
        }
    item = data.setdefault(int(thread_id), {
        "thread_id": int(thread_id), "name": "", "category_key": None,
    })
    if name:
        item["name"] = name
    if keep_existing:
        if category_key:
            item["category_key"] = category_key
    else:
        item["category_key"] = category_key
    await replace_topics(chat_id, list(data.values()))


async def _remove_topic(chat_id: int, thread_id: int):
    rows = await get_topics(chat_id)
    data = [
        {"thread_id": r["thread_id"], "name": r["name"], "category_key": r["category_key"]}
        for r in rows
        if int(r["thread_id"]) != int(thread_id)
    ]
    await replace_topics(chat_id, data)


async def scan_topics(bot: Bot, chat_ref):
    """Підсіває TOPIC_MAP у базу і повертає (chat, rows)."""
    chat = await bot.get_chat(chat_ref)

    hard = dict(TOPIC_MAP)
    hard.update(HARDCODED_TOPICS or {})

    for thread_id, raw_cat in hard.items():
        cat = (raw_cat or "").strip().lower()
        name = CATEGORY_TITLE.get(cat, raw_cat)
        category = None if cat in IGNORED_TOPIC_CATEGORIES else cat
        await _save_topic(
            chat.id, int(thread_id), name, category, keep_existing=False
        )

    rows = await get_topics(chat.id)
    for row in rows:
        logger.info(
            "TOPIC chat=%s thread=%s name=%r cat=%s",
            chat.id, row["thread_id"], row["name"], row["category_key"],
        )
    logger.info("TOPIC SCAN chat=%s topics=%s", chat.id, len(rows))
    return chat, rows


async def _learn_topic(message: Message, bot: Bot):
    """Запам'ятовує гілку, у якій написано повідомлення.

    - службове «тему створено/перейменовано» — беремо назву;
    - адміністратор написав у гілці коротке слово-категорію
      (напр. «техніка») — прив'язуємо гілку до цієї категорії.
    """
    chat = message.chat
    thread_id = message.message_thread_id
    if not thread_id:
        return

    name = ""
    created = getattr(message, "forum_topic_created", None)
    edited = getattr(message, "forum_topic_edited", None)
    if created and created.name:
        name = created.name
    elif edited and edited.name:
        name = edited.name

    is_admin = (
        bool(ADMIN_ID)
        and message.from_user is not None
        and message.from_user.id == ADMIN_ID
    )

    category = category_from_text(name) if name else None
    typed_keyword = False
    force_clear = False

    if is_admin:
        text = (message.text or message.caption or "").strip()
        if text and len(text) <= 40:
            low = " ".join(text.lower().split())
            cat = _exact_category(text)
            if not cat and (low in TOPIC_MAP.values() or low in IGNORED_TOPIC_CATEGORIES):
                cat = low
            if cat:
                typed_keyword = True
                if cat in IGNORED_TOPIC_CATEGORIES:
                    category = None
                    force_clear = True
                else:
                    category = cat
                    if not name:
                        name = CATEGORY_TITLE.get(cat, cat)

    if not name and not category and not force_clear:
        return

    existing = await get_topic(chat.id, thread_id)
    new_name = name or (existing["name"] if existing else "")
    new_cat = None if force_clear else (
        category or (existing["category_key"] if existing else None)
    )
    if existing and existing["name"] == new_name and existing["category_key"] == new_cat:
        if typed_keyword:
            await _confirm_topic(message, bot, thread_id, new_cat, ignored=force_clear)
        return

    await _save_topic(
        chat.id, thread_id, new_name,
        None if force_clear else category,
        keep_existing=(category is None and not force_clear),
    )
    logger.info(
        "TOPIC LEARN chat=%s thread=%s name=%r cat=%s",
        chat.id, thread_id, new_name, new_cat,
    )
    if typed_keyword:
        await _confirm_topic(message, bot, thread_id, new_cat, ignored=force_clear)


async def _confirm_topic(message: Message, bot: Bot, thread_id: int, category_key,
                         ignored: bool = False):
    """Прибирає службове слово адміністратора і показує, що гілку збережено."""
    try:
        await message.delete()
    except Exception:
        pass
    label = "не модерувати" if ignored else _cat_label(category_key)
    try:
        await bot.send_message(
            message.chat.id,
            f"✅ Гілка налаштована: <b>{label}</b>\n"
            f"thread_id: <code>{thread_id}</code>",
            message_thread_id=thread_id,
            disable_notification=True,
        )
    except Exception as e:
        logger.warning(
            "topic confirm failed chat=%s thread=%s: %s",
            message.chat.id, thread_id, e,
        )


def _is_target_chat(chat) -> bool:
    if not GROUP_CHAT_ID:
        return False
    if isinstance(GROUP_CHAT_ID, int):
        return chat.id == GROUP_CHAT_ID
    return (chat.username or "").lower() == str(GROUP_CHAT_ID).lstrip("@").lower()


async def _show_setup_id(bot: Bot, message: Message):
    """Поки група не налаштована — один раз показуємо її chat_id."""
    chat = message.chat
    if chat.id in _setup_notified:
        return
    _setup_notified.add(chat.id)
    try:
        await bot.send_message(
            chat.id,
            f"🔧 <b>Налаштування</b>\n\n"
            f"chat_id цієї групи:\n<code>{chat.id}</code>\n\n"
            f"Скопіюй число і надішли розробнику.",
            message_thread_id=message.message_thread_id,
        )
    except Exception as e:
        logger.warning("setup id failed chat=%s: %s", chat.id, e)


# ---------------------------------------------------------------- команди

def _is_admin(message: Message) -> bool:
    return bool(ADMIN_ID) and bool(message.from_user) and message.from_user.id == ADMIN_ID


@router.message(Command("version"))
async def cmd_version(message: Message):
    await message.answer(
        f"🤖 <b>Барахолка v3</b>\n"
        f"Версія: <code>{CODE_VERSION}</code>\n"
        f"Група: <code>{GROUP_CHAT_ID}</code>\n"
        f"Тестовий режим: <code>{'так' if TEST_MODE else 'ні'}</code>"
    )


@router.message(Command("chatid", "id", "topicid"))
async def cmd_chatid(message: Message, bot: Bot):
    lines = [f"chat_id: <code>{message.chat.id}</code>", f"type: {message.chat.type}"]
    if message.chat.title:
        lines.append(f"назва: {message.chat.title}")
    if message.message_thread_id:
        lines.append(f"thread_id: <code>{message.message_thread_id}</code>")
    text = "\n".join(lines)
    # Важливо: НЕ передавати message_thread_id у message.answer —
    # aiogram додає його сам, і повторний аргумент спричиняє помилку.
    try:
        await message.answer(text)
    except Exception as e:
        logger.warning("chatid answer failed: %s", e)
        try:
            await bot.send_message(
                message.chat.id, text,
                message_thread_id=message.message_thread_id,
            )
        except Exception as e2:
            logger.warning("chatid fallback failed: %s", e2)


@router.message(Command("pinhelp"))
async def cmd_pinhelp(message: Message, bot: Bot):
    """Надсилає готове повідомлення з кнопкою бота для закріплення."""
    if message.chat.type == "private" and not _is_admin(message):
        return
    if not bot_username:
        await message.answer("Бот ще не готовий, спробуйте за хвилину.")
        return
    url = bot_start_url("new") or f"https://t.me/{bot_username}"
    text = (
        "📌 <b>Як розмістити оголошення</b>\n\n"
        "Щоб подати оголошення, натисніть кнопку нижче — бот відкриється в приваті "
        "і допоможе створити оголошення крок за кроком.\n\n"
        "Також можна написати боту напряму: @" + bot_username + "\n\n"
        "❗️Оголошення в тематичних гілках публікуються через бота."
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Створити оголошення", url=url)],
        [InlineKeyboardButton(text="💬 Відкрити бота", url=f"https://t.me/{bot_username}")],
    ])
    sent = await message.answer(text, reply_markup=kb, disable_web_page_preview=True)

    # Якщо адмін викликав у групі — пробуємо одразу закріпити.
    if message.chat.type != "private" and _is_admin(message):
        try:
            await bot.pin_chat_message(message.chat.id, sent.message_id, disable_notification=True)
            await message.answer("✅ Повідомлення закріплено.")
        except Exception as e:
            await message.answer(
                "Повідомлення надіслано, але закріпити не вдалося. "
                "Закріпіть його вручну (боту потрібне право «Закріплювати повідомлення»).\n"
                f"Причина: <code>{escape(str(e))}</code>"
            )


@router.message(Command("scan"))
async def cmd_scan(message: Message, bot: Bot):
    if not _is_admin(message):
        return
    if not GROUP_CHAT_ID:
        await message.answer("❌ GROUP_CHAT_ID не заданий у змінних середовища.")
        return
    try:
        chat, rows = await scan_topics(bot, GROUP_CHAT_ID)
    except Exception as e:
        await message.answer(
            f"❌ Не вдалося просканувати: <code>{e}</code>\n\n"
            "Бот має бути адміном групи з правом «Керувати темами»."
        )
        return

    if not rows:
        cats = ", ".join(c["key"] for c in CATEGORIES)
        await message.answer(
            "ℹ️ <b>Бот поки не знає жодної гілки.</b>\n\n"
            "Telegram не показує боту список тем, тому гілки додаються вручну:\n"
            "1. Зайди в кожну гілку групи.\n"
            f"2. Напиши там назву категорії: <b>{cats}</b>.\n"
            "3. Бот відповість «✅ Гілка налаштована».\n\n"
            "Після цього знову відправ /scan."
        )
        return

    mapped = [r for r in rows if r["category_key"]]
    lines = "\n".join(
        f"{r['thread_id']} — {r['name']} [{_cat_label(r['category_key'])}]"
        for r in rows
    )
    await message.answer(
        f"✅ Група <code>{chat.id}</code>: гілок {len(rows)}, "
        f"з категорією {len(mapped)}.\n\n{lines}"
    )


@router.message(Command("map"))
async def cmd_map(message: Message, bot: Bot):
    """Ручна прив'язка: /map <thread_id> <категорія>."""
    if not _is_admin(message):
        return
    if not GROUP_CHAT_ID:
        await message.answer("❌ GROUP_CHAT_ID не заданий.")
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) != 3 or not parts[1].isdigit():
        await message.answer(
            "Використання: <code>/map thread_id категорія</code>\n"
            "Наприклад: <code>/map 33 техніка</code>\n\n"
            f"Категорії: {', '.join(c['key'] for c in CATEGORIES)}"
        )
        return
    thread_id = int(parts[1])
    raw = " ".join(parts[2].lower().split())
    cat = _exact_category(raw)
    if not cat and (raw in TOPIC_MAP.values() or raw in IGNORED_TOPIC_CATEGORIES):
        cat = raw
    if not cat:
        available = sorted(set(list(CATEGORY_TITLE.keys()) + list(TOPIC_MAP.values())))
        await message.answer(
            f"❌ Невідома категорія. Доступні: {', '.join(available)}"
        )
        return
    try:
        chat = await bot.get_chat(GROUP_CHAT_ID)
    except Exception as e:
        await message.answer(f"❌ Не бачу групу: <code>{e}</code>")
        return
    ignored = cat in IGNORED_TOPIC_CATEGORIES
    label = "не модерувати" if ignored else _cat_label(cat)
    await _save_topic(
        chat.id, thread_id, cat if ignored else label,
        None if ignored else cat, keep_existing=False,
    )
    await message.answer(f"✅ Гілка <code>{thread_id}</code> → {label}")


@router.message(Command("unmap"))
async def cmd_unmap(message: Message, bot: Bot):
    """Прибирає прив'язку гілки: /unmap <thread_id>."""
    if not _is_admin(message):
        return
    if not GROUP_CHAT_ID:
        await message.answer("❌ GROUP_CHAT_ID не заданий.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Використання: <code>/unmap thread_id</code>")
        return
    thread_id = int(parts[1])
    chat = await bot.get_chat(GROUP_CHAT_ID)
    await _remove_topic(chat.id, thread_id)
    await message.answer(f"✅ Гілку <code>{thread_id}</code> прибрано з мапи.")


async def _set_topics_closed(bot: Bot, chat_id: int, closed: bool):
    """Закриває або відкриває всі відомі тематичні гілки.

    У закритій гілці писати можуть лише адміністратори та бот.
    Загальний чат (thread_id=None) не чіпаємо — він завжди відкритий.
    """
    rows = await get_topics(chat_id)
    done, failed = [], []
    for row in rows:
        tid = int(row["thread_id"])
        # Службові гілки («Правила» тощо) не закриваємо.
        if closed and is_ignored_topic(row["name"] or ""):
            continue
        try:
            if closed:
                await bot.close_forum_topic(
                    chat_id=chat_id, message_thread_id=tid
                )
            else:
                await bot.reopen_forum_topic(
                    chat_id=chat_id, message_thread_id=tid
                )
            done.append(tid)
        except Exception as e:
            failed.append(f"{tid} ({e})")
    return done, failed


@router.message(Command("lock"))
async def cmd_lock(message: Message, bot: Bot):
    """Закриває всі тематичні гілки: писати зможуть лише адміни й бот."""
    if not _is_admin(message):
        return
    if not GROUP_CHAT_ID:
        await message.answer("❌ GROUP_CHAT_ID не заданий.")
        return
    try:
        chat = await bot.get_chat(GROUP_CHAT_ID)
    except Exception as e:
        await message.answer(f"❌ Не бачу групу: <code>{e}</code>")
        return
    done, failed = await _set_topics_closed(bot, chat.id, closed=True)
    text = (
        "🔒 <b>Тематичні гілки закрито</b>\n\n"
        f"Закрито: {', '.join(map(str, done)) or '—'}\n"
        "Писати в них можуть лише адміністратори та бот.\n"
        "Загальний чат залишився відкритим."
    )
    if failed:
        text += "\n\n⚠️ Не вдалося: " + "; ".join(failed[:5])
    await message.answer(text)


@router.message(Command("unlock"))
async def cmd_unlock(message: Message, bot: Bot):
    """Відкриває тематичні гілки для всіх."""
    if not _is_admin(message):
        return
    if not GROUP_CHAT_ID:
        await message.answer("❌ GROUP_CHAT_ID не заданий.")
        return
    try:
        chat = await bot.get_chat(GROUP_CHAT_ID)
    except Exception as e:
        await message.answer(f"❌ Не бачу групу: <code>{e}</code>")
        return
    done, failed = await _set_topics_closed(bot, chat.id, closed=False)
    text = (
        "🔓 <b>Тематичні гілки відкрито</b>\n\n"
        f"Відкрито: {', '.join(map(str, done)) or '—'}"
    )
    if failed:
        text += "\n\n⚠️ Не вдалося: " + "; ".join(failed[:5])
    await message.answer(text)


@router.message(Command("topics"))
async def cmd_topics(message: Message, bot: Bot):
    if not _is_admin(message):
        return
    if not GROUP_CHAT_ID:
        await message.answer("❌ GROUP_CHAT_ID не заданий.")
        return
    try:
        chat = await bot.get_chat(GROUP_CHAT_ID)
    except Exception as e:
        await message.answer(f"❌ Не бачу групу: <code>{e}</code>")
        return
    rows = await get_topics(chat.id)
    if not rows:
        await message.answer("Мапа порожня. Виконайте /scan — там буде підказка.")
        return
    lines = "\n".join(
        f"{row['thread_id']} — {row['name']} [{_cat_label(row['category_key'])}]"
        for row in rows
    )
    await message.answer(f"📋 Гілки групи <code>{chat.id}</code>:\n{lines}")


# ---------------------------------------------------------------- модерація

@router.message(
    F.chat.type.in_({"group", "supergroup"}),
    ~F.text.startswith("/"),
)
async def moderate_group(message: Message, bot: Bot):
    chat = message.chat
    if not GROUP_CHAT_ID:
        await _show_setup_id(bot, message)
        return

    if not _is_target_chat(chat):
        return

    await _learn_topic(message, bot)

    thread_id = message.message_thread_id
    if not thread_id:
        return

    topic = await get_topic(chat.id, thread_id)
    if not topic or not topic["category_key"]:
        return

    user = message.from_user
    if not user or user.is_bot:
        return

    is_admin_user = bool(ADMIN_ID) and user.id == ADMIN_ID
    if is_admin_user and not TEST_MODE:
        return

    if not is_admin_user:
        try:
            member = await bot.get_chat_member(chat.id, user.id)
            if member.status in ("administrator", "creator"):
                return
        except Exception:
            pass

        try:
            await bot.delete_message(chat.id, message.message_id)
        except Exception as e:
            logger.warning(
                "delete failed chat=%s msg=%s: %s",
                chat.id, message.message_id, e,
            )
            return

    now_ts = time.monotonic()
    key = (chat.id, thread_id)
    last = prompts.get(key)
    if last and now_ts - last["ts"] < PROMPT_COOLDOWN:
        # Підказка вже недавно була — не спамимо.
        return

    if last:
        try:
            await bot.delete_message(chat.id, last["message_id"])
        except Exception:
            pass

    try:
        prompt = await bot.send_message(
            chat.id,
            "🤖 <b>Хочете продати товар?</b>\n"
            "Натисніть кнопку — і створимо оголошення в приватному чаті.",
            reply_markup=prompt_kb(bot_username, chat.id, thread_id),
            message_thread_id=thread_id,
            disable_notification=True,
        )
        prompts[key] = {"message_id": prompt.message_id, "ts": now_ts}
    except Exception as e:
        logger.warning("prompt failed chat=%s thread=%s: %s", chat.id, thread_id, e)


# ---------------------------------------------------------------- аукціон

def _bid_status_text(ad: dict) -> str:
    title = escape(ad.get("title") or "")
    start_price = int(ad.get("start_price") or ad.get("price_value") or 0)
    current = ad.get("current_bid")
    step = int(ad.get("bid_step") or 1)
    count = int(ad.get("bid_count") or 0)
    end_at = ad.get("auction_end_at")
    finished = False
    dt = _parse_dt(end_at)
    if dt and datetime.now() >= dt:
        finished = True
    min_next = (int(current) + step) if current is not None else start_price
    lines = [
        "🔨 <b>Аукціон</b>",
        "",
        f"<b>{title}</b>",
        "",
        f"💰 Стартова ціна: {money(start_price)} грн",
        f"📈 Поточна ставка: {(money(int(current)) + ' грн') if current is not None else 'ще немає'}",
        f"➕ Крок ставки: {money(step)} грн",
        f"👥 Кількість ставок: {count}",
        f"⏳ Завершення: {_fmt_dt(end_at)}" + ("" if not end_at else f" ({_fmt_left(end_at)})"),
    ]
    if finished:
        if current is not None:
            winner = escape(ad.get("current_bidder_name") or "учасник")
            lines += ["", f"🏁 <b>Аукціон завершено.</b> Переможець: {winner} ({money(int(current))} грн)."]
        else:
            lines += ["", "🏁 <b>Аукціон завершено.</b> Ставок не було."]
    else:
        lines += ["", f"✅ Мінімальна наступна ставка: <b>{money(min_next)} грн</b>"]
    return "\n".join(lines)


def _bid_screen_kb(ad_id: int, min_next: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"✅ Поставити {money(min_next)} грн", callback_data=f"bid:place:{ad_id}:{min_next}")],
        [InlineKeyboardButton(text="✏️ Ввести свою суму", callback_data=f"bid:custom:{ad_id}")],
        [InlineKeyboardButton(text="📜 Історія ставок", callback_data=f"bid:hist:{ad_id}")],
        [InlineKeyboardButton(text="🔄 Оновити", callback_data=f"bid:refresh:{ad_id}")],
        [InlineKeyboardButton(text="🏠 Головне меню", callback_data="menu:home")],
    ])


async def _show_bid_screen(message: Message, state: FSMContext, ad_id: int,
                           *, edit: bool = False):
    ad = await get_ad(ad_id)
    if not ad:
        await message.answer("Оголошення не знайдено.", reply_markup=main_menu())
        return
    if not ad["auction"]:
        await message.answer("Це оголошення не є аукціоном.", reply_markup=main_menu())
        return
    d = dict(ad)
    start_price = int(d.get("start_price") or d.get("price_value") or 0)
    step = int(d.get("bid_step") or 1)
    current = d.get("current_bid")
    min_next = (int(current) + step) if current is not None else start_price
    text = _bid_status_text(d)
    markup = _bid_screen_kb(ad_id, min_next)
    await state.clear()
    if edit:
        try:
            await message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
            return
        except Exception:
            pass
    await message.answer(text, reply_markup=markup, disable_web_page_preview=True)


@router.callback_query(F.data.startswith("bid:open:"))
async def bid_open(q: CallbackQuery, state: FSMContext):
    try:
        ad_id = int(q.data.split(":")[-1])
    except ValueError:
        await q.answer("Помилка", show_alert=True); return
    await q.answer()
    await _show_bid_screen(q.message, state, ad_id)


@router.callback_query(F.data.startswith("bid:refresh:"))
async def bid_refresh(q: CallbackQuery, state: FSMContext):
    try:
        ad_id = int(q.data.split(":")[-1])
    except ValueError:
        await q.answer("Помилка", show_alert=True); return
    await q.answer()
    await _show_bid_screen(q.message, state, ad_id, edit=True)


@router.callback_query(F.data.startswith("bid:hist:"))
async def bid_history(q: CallbackQuery):
    try:
        ad_id = int(q.data.split(":")[-1])
    except ValueError:
        await q.answer("Помилка", show_alert=True); return
    ad = await get_ad(ad_id)
    if not ad:
        await q.answer("Не знайдено", show_alert=True); return
    bids = await get_bids(ad_id, limit=10)
    if not bids:
        await q.answer("Ставок ще немає.", show_alert=True); return
    lines = [f"📜 <b>Історія ставок</b>\n<b>{escape(ad['title'] or '')}</b>\n"]
    for i, b in enumerate(bids, 1):
        name = escape(b["full_name"] or b["username"] or "Учасник")
        when = _fmt_dt(b["created_at"])
        lines.append(f"{i}. {money(int(b['amount']))} грн — {name} ({when})")
    await q.answer()
    await q.message.answer("\n".join(lines), disable_web_page_preview=True)


@router.callback_query(F.data.startswith("bid:place:"))
async def bid_place(q: CallbackQuery, state: FSMContext, bot: Bot):
    try:
        _, _, raw_id, raw_amount = q.data.split(":")
        ad_id = int(raw_id); amount = int(raw_amount)
    except Exception:
        await q.answer("Помилка", show_alert=True); return
    await _apply_bid(q, bot, ad_id, amount, state)


@router.callback_query(F.data.startswith("bid:custom:"))
async def bid_custom(q: CallbackQuery, state: FSMContext):
    try:
        ad_id = int(q.data.split(":")[-1])
    except ValueError:
        await q.answer("Помилка", show_alert=True); return
    ad = await get_ad(ad_id)
    if not ad:
        await q.answer("Не знайдено", show_alert=True); return
    start_price = int(ad["start_price"] or ad["price_value"] or 0)
    step = int(ad["bid_step"] or 1)
    current = ad["current_bid"]
    min_next = (int(current) + step) if current is not None else start_price
    await state.set_state(BidForm.amount)
    await state.update_data(bid_ad_id=ad_id)
    await q.answer()
    await q.message.answer(
        f"✏️ Введіть вашу ставку числом (мінімум {money(min_next)} грн):",
        reply_markup=cancel_kb(),
    )


@router.message(StateFilter(BidForm.amount), F.text)
async def bid_custom_input(message: Message, state: FSMContext, bot: Bot):
    raw = (message.text or "").replace(" ", "").replace("грн", "").replace("₴", "").strip()
    if not raw.isdigit():
        await message.answer("Введіть суму числом, напр. 1500.")
        return
    amount = int(raw)
    data = await state.get_data()
    ad_id = int(data.get("bid_ad_id") or 0)
    if not ad_id:
        await state.clear(); await message.answer("Сесія ставки втрачена. Відкрийте аукціон ще раз."); return
    ok, msg_text, updated = await place_bid(ad_id, message.from_user.id,
                                            message.from_user.username or "",
                                            message.from_user.full_name or "", amount)
    if not ok:
        await message.answer(msg_text)
        return
    await state.clear()
    await _after_bid_success(message, bot, updated, amount)
    await _show_bid_screen(message, state, ad_id)


async def _apply_bid(q: CallbackQuery, bot: Bot, ad_id: int, amount: int, state: FSMContext):
    ok, msg_text, updated = await place_bid(ad_id, q.from_user.id,
                                            q.from_user.username or "",
                                            q.from_user.full_name or "", amount)
    if not ok:
        await q.answer(msg_text, show_alert=True)
        return
    await q.answer("✅ Ставку прийнято!")
    await _after_bid_success(q.message, bot, updated, amount, actor=q.from_user)
    await _show_bid_screen(q.message, state, ad_id, edit=True)


async def _after_bid_success(message: Message, bot: Bot, updated: dict, amount: int,
                             actor=None):
    """Після ставки: оновлюємо пост у групі та повідомляємо продавця/попереднього."""
    ad_id = int(updated["id"])
    # Оновлюємо пост у групі (редагуємо перше повідомлення з текстом).
    try:
        mids = json.loads(updated.get("group_message_ids") or "[]")
    except Exception:
        mids = []
    chat_id = updated.get("chat_id")
    thread_id = updated.get("thread_id")
    if chat_id and thread_id and mids:
        data = dict(updated)
        data["photos"] = await get_ad_photos(ad_id)
        data["delivery"] = [p.strip() for p in str(updated.get("delivery") or "").split(",") if p.strip()]
        data["contact_username"] = updated.get("contact_username") or ""
        new_text = build_ad_text(data)
        # редагуємо перший текстовий/підпис — простіше: перше повідомлення
        try:
            first_mid = int(mids[0])
            # пробуємо як текст
            try:
                await bot.edit_message_text(new_text, chat_id=int(chat_id), message_id=first_mid)
            except Exception:
                try:
                    await bot.edit_message_caption(chat_id=int(chat_id), message_id=first_mid, caption=new_text[:1024], parse_mode="HTML")
                except Exception:
                    pass
        except Exception:
            pass

    # повідомляємо продавця
    seller_id = int(updated.get("user_id") or 0)
    bidder_name = escape((actor.full_name if actor else updated.get("current_bidder_name")) or "Учасник")
    title = escape(updated.get("title") or "")
    if seller_id and (not actor or actor.id != seller_id):
        try:
            await bot.send_message(
                seller_id,
                f"🔨 <b>Нова ставка в аукціоні!</b>\n\n"
                f"Товар: <b>{title}</b>\n"
                f"Ставка: <b>{money(amount)} грн</b>\n"
                f"Від: {bidder_name}",
            )
        except Exception:
            pass


# ---------------------------------------------------------------- будь-який текст

@router.message(F.chat.type == "private", StateFilter(None), F.text)
async def private_any_text(message: Message, state: FSMContext):
    """Будь-яке повідомлення в приваті показує меню з кнопками.

    Працює лише коли користувач не в процесі створення оголошення,
    пошуку чи написання повідомлення продавцю.
    """
    await message.answer(WELCOME_TEXT, reply_markup=main_menu())


# ===========================================================================
# 10. ЗАПУСК
# ===========================================================================

class UpdateLogger(BaseMiddleware):
    """Пише в лог, з якого чату прийшло повідомлення (для налаштування ID)."""

    async def __call__(self, handler, event, data):
        try:
            msg = getattr(event, "message", None) or getattr(event, "edited_message", None)
            if msg is not None:
                logger.info(
                    "UPDATE chat=%s type=%s title=%r thread=%s from=%s text=%r",
                    msg.chat.id,
                    msg.chat.type,
                    msg.chat.title,
                    msg.message_thread_id,
                    msg.from_user.id if msg.from_user else None,
                    (msg.text or msg.caption or "")[:80],
                )
            else:
                cq = getattr(event, "callback_query", None)
                if cq is not None:
                    logger.info(
                        "CALLBACK chat=%s data=%r from=%s",
                        cq.message.chat.id if cq.message else None,
                        cq.data,
                        cq.from_user.id if cq.from_user else None,
                    )
        except Exception:
            pass
        return await handler(event, data)


async def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )

    if not BOT_TOKEN:
        logger.error(
            "TOKEN не заданий. Додайте змінну TOKEN у Railway (токен від @BotFather)."
        )
        sys.exit(1)

    global bot_username

    await init_db()

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    me = await bot.get_me()
    bot_username = me.username or ""
    logger.info(
        "Bot @%s (id=%s) started, version=%s, test_mode=%s",
        bot_username, me.id, CODE_VERSION, TEST_MODE,
    )
    logger.info("DB_PATH=%s", DB_PATH)

    # Разова перевірка: повертаємо адміністратору оголошення, які стара
    # версія помилково зберегла з user_id бота.
    try:
        moved = await fix_ads_owner(me.id, ADMIN_ID)
        if moved:
            logger.info("Fixed ads owner: bot(%s) -> admin(%s), ads=%s",
                        me.id, ADMIN_ID, moved)
    except Exception as e:
        logger.warning("fix_ads_owner failed: %s", e)

    if GROUP_CHAT_ID:
        try:
            chat, rows = await scan_topics(bot, GROUP_CHAT_ID)
            mapped = sum(1 for row in rows if row["category_key"])
            logger.info(
                "Startup scan: chat=%s topics=%s mapped=%s", chat.id, len(rows), mapped
            )
        except Exception as e:
            logger.warning("Startup scan failed: %s", e)
    else:
        logger.warning("GROUP_CHAT_ID не заданий — публікація і модерація вимкнені")

    dp = Dispatcher(storage=MemoryStorage())
    dp.update.outer_middleware(UpdateLogger())
    dp.include_router(router)

    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Головне меню"),
            BotCommand(command="cancel", description="Скасувати створення"),
            BotCommand(command="version", description="Версія бота"),
        ]
    )
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Stopped")
