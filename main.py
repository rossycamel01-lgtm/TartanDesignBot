import os
import asyncio
import logging
import random
import string
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import FastAPI, Request
import uvicorn

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    InputMediaPhoto,
    FSInputFile,
    BotCommand,
)

from yookassa import Configuration, Payment

from materials import MATERIALS  # твоя таблица материалов

# ====================== НАСТРОЙКИ ======================

# Всё берём из переменных окружения!
BOT_TOKEN = os.getenv("BOT_TOKEN")
YOOKASSA_SHOP_ID = os.getenv("YOOKASSA_SHOP_ID")
YOOKASSA_SECRET_KEY = os.getenv("YOOKASSA_SECRET_KEY")

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN is not set in environment")

if not (YOOKASSA_SHOP_ID and YOOKASSA_SECRET_KEY):
    logging.warning("YooKassa credentials are not set. Payments will not work.")

# Настраиваем YooKassa SDK
if YOOKASSA_SHOP_ID and YOOKASSA_SECRET_KEY:
    Configuration.account_id = YOOKASSA_SHOP_ID
    Configuration.secret_key = YOOKASSA_SECRET_KEY

BOT_USERNAME = "TartanDesignBot"  # юзернейм бота в Telegram (без @)

USERS_FILE = Path("users.txt")
USERS_FILE.touch(exist_ok=True)

IMAGES_DIR = Path("images")
IMAGES_DIR.mkdir(exist_ok=True)

PLACEHOLDER_IMAGE = IMAGES_DIR / "placeholder_start.jpg"

if not PLACEHOLDER_IMAGE.exists():
    try:
        from PIL import Image

        img = Image.new("RGB", (600, 400), color="white")
        img.save(PLACEHOLDER_IMAGE)
    except Exception:
        pass

LAST_BOT_MESSAGE: dict[int, int] = {}

# МСК: берём как UTC + 3 часа (без tzdata)
MOSCOW_OFFSET = timedelta(hours=3)


def now_moscow() -> datetime:
    """Текущее время по МСК (naive datetime, но всегда в МСК)."""
    return datetime.utcnow() + MOSCOW_OFFSET


def format_expiry(dt: datetime | None) -> str:
    """Формат для отображения пользователю."""
    if not dt:
        return "—"
    return dt.strftime("%H.%M %d.%m.%Y") + " (МСК)"


def format_expiry_for_file(dt: datetime | None) -> str:
    """Формат для записи в TXT: 12.40 20.11.2025 (без МСК и без таймзоны)."""
    if not dt:
        return ""
    return dt.strftime("%H.%M %d.%m.%Y")


def parse_expiry_from_file(s: str) -> datetime | None:
    """Парсинг из формата TXT: 12.40 20.11.2025 в naive datetime (МСК)."""
    s = s.strip()
    if not s:
        return None
    try:
        return datetime.strptime(s, "%H.%M %d.%m.%Y")
    except ValueError:
        return None


# ====================== UI-СХЕМА ЭКРАНОВ ======================

UI_SCREENS = {
    "start": {
        "image": "MAIN_IMG/MainMenuB.png",
        "caption": (
            "<b>🤍 ТераБайт премиум материалов !\n\n</b>"
            "<b>Получите доступ за 1 ₽ на сутки, далее 249 ₽ в месяц, если понравится.</b>"
            "<b> Материалы обновляются ежедневно.</b>"
        ),
        "keyboard": [
            [{"text": "Каталог", "callback": "menu:catalog"}],
            [
                {"text": "Оплата", "callback": "menu:payment"},
                {"text": "Профиль", "callback": "menu:profile"},
            ],
        ],
    },

    "catalog_locked": {
        "image": "MAIN_IMG/privet.png",
        "caption": "<b>Для доступа к каталогу, пожалуйста, оплатите подписку !</b>",
        "keyboard": [
            [{"text": "Оплатить", "callback": "menu:payment"}],
            [{"text": "Главное меню", "callback": "menu:main"}],
        ],
    },

    "catalog_root": {
        "image": "MAIN_IMG/Catalog.png",
        "caption": "",
    },

    "payment": {
        "image": "MAIN_IMG/PayMoment.png",
        "caption": (
            "<b>Оплачивая, вы принимаете "
            "<a href='https://telegra.ph/Publichnaya-oferta-o-zaklyuchenii-dogovora-informacionno-konsultacionnyh-uslug-08-03'>"
            "публичную оферту </a></b>"
            "<b>и соглашение о присоединении к "
            "<a href='https://telegra.ph/Soglashenie-o-prisoedinenii-k-rekurrentnoj-sisteme-platezhej-07-24'>"
            "рекуррентной системе платежей</a></b>"
            "\n\n"
            "<b>Перед оплатой рекомендуем отключить VPN.</b>"
        ),
        "keyboard": [
            [{"text": "1 ₽ — Сутки", "callback": "pay:1day"}],
            [{"text": "249 ₽ — Месяц", "callback": "pay:30day"}],
            [{"text": "700 ₽ — 3 Месяца ( - 10% )", "callback": "pay:3months"}],
            [{"text": "1200 ₽ — 6 Месяцев ( - 20% )", "callback": "pay:6months"}],
            [{"text": "Главное меню", "callback": "menu:main"}],
        ],
    },

    "profile": {
        "image": "MAIN_IMG/PROFILE.png",
    },

    "profile_change_tariff": {
        "image": "MAIN_IMG/NewSub.png",
    },

    "profile_disable_confirm": {
        "image": "MAIN_IMG/Close.png",
    },
}

# ====================== КАРТИНКИ ДЛЯ КАТЕГОРИЙ ======================

CATEGORY_SCREENS = {
    "Мокапы": {"image": r"CATALOG_IMG/Мокапы.png", "caption": ""},
    "Шрифты": {"image": r"CATALOG_IMG/Шрифты.png", "caption": ""},
    "Текстуры": {"image": r"CATALOG_IMG/Текстуры.png", "caption": ""},
    "Фигуры": {"image": r"CATALOG_IMG/Фигуры.png", "caption": ""},
    "Анимация": {"image": r"CATALOG_IMG/Анимация.png", "caption": ""},
    "Эффекты": {"image": r"CATALOG_IMG/Эффекты.png", "caption": ""},
    "Шаблоны": {"image": r"CATALOG_IMG/Шаблоны.png", "caption": ""},
    "Кисти": {"image": r"CATALOG_IMG/Кисти.png", "caption": ""},
    "Фоны": {"image": r"CATALOG_IMG/Фоны.png", "caption": ""},
    "Иконки": {"image": r"CATALOG_IMG/Иконки.png", "caption": ""},
    "Градиенты": {"image": r"CATALOG_IMG/Градиенты.png", "caption": ""},
    "Праздники": {"image": r"CATALOG_IMG/Праздники.png", "caption": ""},
}


def get_screen_image(screen_id: str) -> FSInputFile:
    cfg = UI_SCREENS.get(screen_id, {})
    img_name = cfg.get("image", "")
    img_path = IMAGES_DIR / img_name if img_name else PLACEHOLDER_IMAGE
    if not img_path.exists():
        img_path = PLACEHOLDER_IMAGE
    return FSInputFile(img_path)


def get_category_image(category: str) -> FSInputFile:
    cfg = CATEGORY_SCREENS.get(category, {})
    img_name = cfg.get("image", "")
    img_path = IMAGES_DIR / img_name if img_name else PLACEHOLDER_IMAGE
    if not img_path.exists():
        img_path = PLACEHOLDER_IMAGE
    return FSInputFile(img_path)


def get_category_caption(category: str) -> str:
    cfg = CATEGORY_SCREENS.get(category, {})
    return cfg.get("caption", "")


# ====================== ТАРИФЫ / РЕКУРРЕНТКА ======================

# days — на сколько дней даёт оплата
# auto_renew + renew_tariff — каким тарифом продлевать автоматически
TARIFFS = {
    "1day": {
        "amount": "1.00",
        "days": 1,
        "title": "1 ₽ — Сутки",
        "auto_renew": True,
        "renew_tariff": "30day",   # после триала продлеваем как месяц
    },
    "30day": {
        "amount": "249.00",
        "days": 30,
        "title": "249 ₽ — Месяц",
        "auto_renew": True,
        "renew_tariff": "30day",
    },
    "3months": {
        "amount": "700.00",
        "days": 90,
        "title": "700 ₽ — 3 Месяца ( - 10% )",
        "auto_renew": True,
        "renew_tariff": "3months",
    },
    "6months": {
        "amount": "1200.00",
        "days": 180,
        "title": "1200 ₽ — 6 Месяцев ( - 20% )",
        "auto_renew": True,
        "renew_tariff": "6months",
    },
}


# ====================== ДАННЫЕ ПОЛЬЗОВАТЕЛЯ ======================

@dataclass
class UserData:
    user_id: int
    username: str
    ref_link: str
    friends_invited: int
    subscription_expires_at: datetime | None
    auto_renew_tariff: str | None = None
    payment_method_id: str | None = None


USERS: dict[int, UserData] = {}


def generate_token(length: int = 10) -> str:
    chars = string.ascii_letters + string.digits
    return "".join(random.choice(chars) for _ in range(length))


def load_users_from_file() -> None:
    USERS.clear()
    if not USERS_FILE.exists():
        return
    with USERS_FILE.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split("|")
            try:
                user_id = int(parts[0])
                username = parts[1]
                ref_link = parts[2] if len(parts) > 2 else ""
                friends_invited = int(parts[3]) if len(parts) > 3 and parts[3] else 0
                expiry_str = parts[4] if len(parts) > 4 else ""
                sub_expires = parse_expiry_from_file(expiry_str)
                auto_renew_tariff = parts[5] if len(parts) > 5 and parts[5] else None
                payment_method_id = parts[6] if len(parts) > 6 and parts[6] else None
            except Exception:
                continue

            USERS[user_id] = UserData(
                user_id=user_id,
                username=username,
                ref_link=ref_link,
                friends_invited=friends_invited,
                subscription_expires_at=sub_expires,
                auto_renew_tariff=auto_renew_tariff,
                payment_method_id=payment_method_id,
            )


def save_users_to_file() -> None:
    with USERS_FILE.open("w", encoding="utf-8") as f:
        for u in USERS.values():
            expiry_str = format_expiry_for_file(u.subscription_expires_at)
            auto_renew = u.auto_renew_tariff or ""
            pm_id = u.payment_method_id or ""
            line = (
                f"{u.user_id}|{u.username}|{u.ref_link}|"
                f"{u.friends_invited}|{expiry_str}|{auto_renew}|{pm_id}\n"
            )
            f.write(line)


def get_or_create_user_data(user_id: int, username: str | None) -> tuple[UserData, bool]:
    load_users_from_file()
    u = USERS.get(user_id)
    if u:
        if username and u.username != username:
            u.username = username
            save_users_to_file()
        return u, False

    username = username or f"id{user_id}"
    token = generate_token(12)
    ref_link = f"https://t.me/{BOT_USERNAME}?start=link_{token}"

    u = UserData(
        user_id=user_id,
        username=username,
        ref_link=ref_link,
        friends_invited=0,
        subscription_expires_at=None,
        auto_renew_tariff=None,
        payment_method_id=None,
    )
    USERS[user_id] = u
    save_users_to_file()
    return u, True


def has_active_subscription(u: UserData) -> bool:
    if not u.subscription_expires_at:
        return False
    return u.subscription_expires_at > now_moscow()


# ====================== РЕФЕРАЛКИ ======================

REFERRALS_PER_DAY = 5  # сколько друзей нужно на 1 сутки подписки


async def handle_referral_start(payload: str, new_user: UserData, is_new: bool):
    if not is_new:
        return
    if not payload.startswith("link_"):
        return

    load_users_from_file()
    inviter: UserData | None = None
    for u in USERS.values():
        if u.user_id == new_user.user_id:
            continue
        if u.ref_link.endswith(payload):
            inviter = u
            break

    if inviter is None:
        return

    inviter.friends_invited += 1

    if inviter.friends_invited % REFERRALS_PER_DAY == 0:
        now = now_moscow()
        base = inviter.subscription_expires_at or now
        if base < now:
            base = now
        inviter.subscription_expires_at = base + timedelta(days=1)

        text = (
            f"<b>🎉 Вы пригласили {REFERRALS_PER_DAY}-го пользователя !\n\n</b>"
            "<b>Вам начислены 1 сутки подписки.\n</b>"
            f"<b>Подписка активна до : {format_expiry(inviter.subscription_expires_at)}</b>"
        )
    else:
        left = REFERRALS_PER_DAY - (inviter.friends_invited % REFERRALS_PER_DAY)
        text = (
            "<b>Вы пригласили нового пользователя !\n</b>"
            f"<b>До получения 1 суток подписки осталось пригласить : {left} чел.</b>"
        )

    save_users_to_file()

    await bot.send_message(chat_id=inviter.user_id, text=text)


# ====================== КАТАЛОГ ======================

CATALOG_CATEGORIES = [
    "Мокапы",
    "Шрифты",
    "Текстуры",
    "Фигуры",
    "Анимация",
    "Эффекты",
    "Шаблоны",
    "Кисти",
    "Фоны",
    "Иконки",
    "Градиенты",
    "Праздники",
]

SUBCATEGORY_LAYOUT = {
    "Мокапы": [
        ["Девайсы"],
        ["Брендинг", "Одежда"],
        ["Реклама", "Полиграфия"],
        ["Каталог"],
    ],
    "Шрифты": [
        ["Мягкие", "Рукописные"],
        ["Тонкие", "Древние"],
        ["Угловатые"],
        ["Каталог"],
    ],
    "Текстуры": [
        ["Наложение", "Обьекты"],
        ["Материалы", "Природа"],
        ["Каталог"],
    ],
    "Фигуры": [
        ["Графичные", "Обьемные"],
        ["Коллажи", "Абстрактные"],
        ["Стикеры"],
        ["Каталог"],
    ],
    "Анимация": [
        ["Переходы", "Эффекты"],
        ["Текст/Титры", "Элементы"],
        ["Шаблоны", "Текстуры"],
        ["Каталог"],
    ],
    "Эффекты": [
        ["Тексты/Обьекты", "Фото/Композиции"],
        ["Каталог"],
    ],
    "Шаблоны": [
        ["Обложки/Постеры"],
        ["Каталог"],
    ],
    "Кисти": [
        ["Для Photoshop", "Для Procreate"],
        ["Каталог"],
    ],
    "Фоны": [
        ["Светлые", "Темные"],
        ["Каталог"],
    ],
    "Иконки": [
        ["Интерфейс", "Обьемные"],
        ["Тематические", "Иллюстрации"],
        ["Каталог"],
    ],
    "Градиенты": [
        ["Смешение"],
        ["Каталог"],
    ],
    "Праздники": [
        ["Шаблоны/Фигуры"],
        ["Обьемные", "Шрифты"],
        ["Каталог"],
    ],
}

DEFAULT_DOWNLOAD_URL = "https://disk.yandex.ru/"


def get_max_index(category: str, subcategory: str) -> int:
    indices = [
        idx
        for (cat, sub, idx) in MATERIALS.keys()
        if cat == category and sub == subcategory
    ]
    return max(indices) if indices else 1


def get_material_info(category: str, subcategory: str, index: int) -> tuple[str, str, Path]:
    key = (category, subcategory, index)
    data = MATERIALS.get(key)

    if data:
        url = data.get("url", DEFAULT_DOWNLOAD_URL)
        caption = data.get("caption") or (
            f"<b>{category} → {subcategory} #{index}</b>\n\nОписание материала."
        )
        image_name = data.get("image") or ""
        image_path = IMAGES_DIR / image_name if image_name else PLACEHOLDER_IMAGE
    else:
        url = DEFAULT_DOWNLOAD_URL
        caption = (
            f"<b>{category} → {subcategory} #{index}</b>\n\nОписание материала пока не задано."
        )
        image_path = PLACEHOLDER_IMAGE

    if not image_path.exists():
        image_path = PLACEHOLDER_IMAGE

    return url, caption, image_path


# ====================== КЛАВЫ ======================

def main_menu_keyboard() -> InlineKeyboardMarkup:
    keyboard = [
        [InlineKeyboardButton(text="Каталог", callback_data="menu:catalog")],
        [
            InlineKeyboardButton(text="Оплата", callback_data="menu:payment"),
            InlineKeyboardButton(text="Профиль", callback_data="menu:profile"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def catalog_root_keyboard() -> InlineKeyboardMarkup:
    rows = []
    for i in range(0, len(CATALOG_CATEGORIES), 2):
        row = []
        for cat in CATALOG_CATEGORIES[i: i + 2]:
            row.append(
                InlineKeyboardButton(
                    text=cat, callback_data=f"catalog_category:{cat}"
                )
            )
        rows.append(row)

    rows.append(
        [InlineKeyboardButton(text="Главное меню", callback_data="menu:main")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def subcategory_keyboard(category: str) -> InlineKeyboardMarkup:
    layout = SUBCATEGORY_LAYOUT.get(category, [])
    rows: list[list[InlineKeyboardButton]] = []

    for row in layout:
        if len(row) == 1 and row[0] == "Каталог":
            rows.append(
                [
                    InlineKeyboardButton(
                        text="Каталог", callback_data="menu:catalog"
                    )
                ]
            )
        else:
            btn_row = []
            for name in row:
                btn_row.append(
                    InlineKeyboardButton(
                        text=name,
                        callback_data=f"material_list:{category}:{name}",
                    )
                )
            rows.append(btn_row)

    if not any(len(r) == 1 and r[0].text == "Каталог" for r in rows):
        rows.append(
            [
                InlineKeyboardButton(
                    text="Каталог", callback_data="menu:catalog"
                )
            ]
        )

    return InlineKeyboardMarkup(inline_keyboard=rows)


def material_item_keyboard(
    category: str, subcategory: str, index: int, total: int, url: str
) -> InlineKeyboardMarkup:
    buttons: list[list[InlineKeyboardButton]] = []

    buttons.append(
        [
            InlineKeyboardButton(
                text="Скачать",
                url=url,
            )
        ]
    )

    nav_row: list[InlineKeyboardButton] = []
    back_cb = f"material_page:{category}:{subcategory}:{index - 1}"
    nav_row.append(InlineKeyboardButton(text="Назад", callback_data=back_cb))

    if index < total:
        next_cb = f"material_page:{category}:{subcategory}:{index + 1}"
        nav_row.append(
            InlineKeyboardButton(text="Далее", callback_data=next_cb)
        )

    buttons.append(nav_row)

    buttons.append(
        [InlineKeyboardButton(text="Каталог", callback_data="menu:catalog")]
    )

    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ====================== БОТ + FASTAPI ======================

logging.basicConfig(level=logging.INFO)

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode="HTML"),
)

dp = Dispatcher()
app = FastAPI()


# ====================== ЭКРАНЫ ======================

async def show_start_screen(message: Message, as_edit: bool):
    cfg = UI_SCREENS.get("start", {})
    caption_text = cfg.get("caption", "")

    chat_id = message.chat.id
    photo = get_screen_image("start")

    keyboard = main_menu_keyboard()

    if as_edit:
        await message.edit_media(
            InputMediaPhoto(media=photo, caption=caption_text),
            reply_markup=keyboard,
        )
        LAST_BOT_MESSAGE[chat_id] = message.message_id
    else:
        old_id = LAST_BOT_MESSAGE.get(chat_id)
        if old_id:
            try:
                await bot.delete_message(chat_id, old_id)
            except Exception:
                pass

        sent = await message.answer_photo(
            photo=photo,
            caption=caption_text,
            reply_markup=keyboard,
        )

        LAST_BOT_MESSAGE[chat_id] = sent.message_id


async def show_category_screen(callback: CallbackQuery, category: str):
    text = get_category_caption(category)
    photo = get_category_image(category)

    await callback.message.edit_media(
        InputMediaPhoto(media=photo, caption=text),
        reply_markup=subcategory_keyboard(category),
    )

    LAST_BOT_MESSAGE[callback.message.chat.id] = callback.message.message_id
    await callback.answer()


async def show_material_page(callback: CallbackQuery, category: str, subcategory: str, index: int):
    if index <= 0:
        await show_category_screen(callback, category)
        return

    total = get_max_index(category, subcategory)
    if index > total:
        index = total

    url, caption, image_path = get_material_info(category, subcategory, index)
    keyboard = material_item_keyboard(category, subcategory, index, total, url)

    photo = FSInputFile(image_path)

    await callback.message.edit_media(
        InputMediaPhoto(media=photo, caption=caption),
        reply_markup=keyboard,
    )

    LAST_BOT_MESSAGE[callback.message.chat.id] = callback.message.message_id
    await callback.answer()


async def show_payment_screen(callback: CallbackQuery, extra_text: str | None):
    cfg = UI_SCREENS.get("payment", {})

    base_text = cfg.get("caption", "")
    text = base_text if not extra_text else f"{extra_text}\n\n{base_text}"

    kb_rows = []
    for row in cfg.get("keyboard", []):
        btn_row = []
        for b in row:
            if "url" in b:
                btn_row.append(InlineKeyboardButton(text=b["text"], url=b["url"]))
            else:
                btn_row.append(InlineKeyboardButton(text=b["text"], callback_data=b["callback"]))
        kb_rows.append(btn_row)

    keyboard = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    photo = get_screen_image("payment")

    await callback.message.edit_media(
        InputMediaPhoto(media=photo, caption=text),
        reply_markup=keyboard,
    )

    LAST_BOT_MESSAGE[callback.message.chat.id] = callback.message.message_id
    await callback.answer()


async def show_catalog_locked_screen(callback: CallbackQuery):
    cfg = UI_SCREENS.get("catalog_locked", {})
    text = cfg.get("caption", "")

    kb_rows = []
    for row in cfg.get("keyboard", []):
        btn_row = []
        for b in row:
            if "url" in b:
                btn_row.append(InlineKeyboardButton(text=b["text"], url=b["url"]))
            else:
                btn_row.append(InlineKeyboardButton(text=b["text"], callback_data=b["callback"]))
        kb_rows.append(btn_row)

    keyboard = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    photo = get_screen_image("catalog_locked")

    await callback.message.edit_media(
        InputMediaPhoto(media=photo, caption=text),
        reply_markup=keyboard,
    )

    LAST_BOT_MESSAGE[callback.message.chat.id] = callback.message.message_id
    await callback.answer()


# ====================== YOOKASSA WEBHOOK ======================

@app.post("/yookassa/webhook")
async def yookassa_webhook(request: Request):
    """
    YooKassa присылает сюда уведомление payment.succeeded.
    Здесь:
    - ставим / продлеваем подписку
    - сохраняем payment_method_id для автосписаний
    """
    data = await request.json()
    event = data.get("event")
    obj = data.get("object", {})

    if event == "payment.succeeded":
        metadata = obj.get("metadata", {}) or {}
        user_id = metadata.get("user_id")
        tariff = metadata.get("tariff")
        auto_renew_tariff = metadata.get("auto_renew_tariff") or ""

        if user_id and tariff in TARIFFS:
            user_id = int(user_id)
            u, _ = get_or_create_user_data(user_id, None)

            info = TARIFFS[tariff]
            days = info["days"]

            now = now_moscow()
            base = u.subscription_expires_at or now
            if base < now:
                base = now

            u.subscription_expires_at = base + timedelta(days=days)

            # сохраним способ оплаты для рекуррента
            payment_method = obj.get("payment_method") or {}
            pm_id = payment_method.get("id")

            if auto_renew_tariff and pm_id:
                u.auto_renew_tariff = auto_renew_tariff
                u.payment_method_id = pm_id

            save_users_to_file()

            await bot.send_message(
                user_id,
                (
                    f"✅ Оплата прошла!\n"
                    f"Тариф: {info['title']}\n"
                    f"Подписка активна до: {format_expiry(u.subscription_expires_at)}"
                    + ("\nАвтопродление включено." if auto_renew_tariff and pm_id else "")
                ),
            )

    return {"ok": True}


# ====================== ПЕРИОДИЧЕСКИЙ БИЛЛИНГ (АВТОСПИСАНИЯ) ======================

async def billing_worker():
    """
    Раз в час:
    - ищем пользователей, у кого закончилась подписка
    - если включено автопродление и есть payment_method_id -> пытаемся списать
    """
    while True:
        try:
            load_users_from_file()
            now = now_moscow()

            for u in list(USERS.values()):
                if (
                    u.subscription_expires_at
                    and u.subscription_expires_at <= now
                    and u.auto_renew_tariff
                    and u.payment_method_id
                ):
                    tariff_code = u.auto_renew_tariff
                    info = TARIFFS.get(tariff_code)
                    if not info:
                        continue

                    try:
                        payment = Payment.create(
                            {
                                "amount": {
                                    "value": info["amount"],
                                    "currency": "RUB",
                                },
                                "payment_method_id": u.payment_method_id,
                                "capture": True,
                                "description": f"Автопродление подписки: {info['title']} (user {u.user_id})",
                                "metadata": {
                                    "user_id": u.user_id,
                                    "tariff": tariff_code,
                                    "auto": True,
                                },
                            }
                        )
                    except Exception:
                        logging.exception("Auto billing error")
                        await bot.send_message(
                            u.user_id,
                            "❌ Не удалось списать оплату за продление подписки. "
                            "Проверьте карту или оформите подписку заново.",
                        )
                        u.auto_renew_tariff = None
                        save_users_to_file()
                        continue

                    if payment.status == "succeeded":
                        new_expiry = now + timedelta(days=info["days"])
                        u.subscription_expires_at = new_expiry
                        save_users_to_file()
                        await bot.send_message(
                            u.user_id,
                            f"✅ Подписка продлена!\n"
                            f"Следующее списание: {format_expiry(new_expiry)}",
                        )
                    else:
                        u.auto_renew_tariff = None
                        save_users_to_file()
                        await bot.send_message(
                            u.user_id,
                            "❌ Не удалось продлить подписку. "
                            "Автосписание отключено. Оформите подписку заново.",
                        )

            await asyncio.sleep(3600)  # раз в час
        except Exception:
            logging.exception("Billing worker crashed, restarting in 60 sec")
            await asyncio.sleep(60)


# ====================== ХЭНДЛЕРЫ ======================

@dp.message(CommandStart())
async def cmd_start(message: Message):
    payload = None
    if message.text:
        parts = message.text.split(maxsplit=1)
        if len(parts) > 1:
            payload = parts[1].strip()

    user = message.from_user
    user_data, created = get_or_create_user_data(user.id, user.username)

    if payload:
        await handle_referral_start(payload, user_data, created)

    await show_start_screen(message, as_edit=False)


@dp.message(Command("menu"))
async def cmd_menu(message: Message):
    await show_start_screen(message, as_edit=False)


@dp.callback_query(F.data.startswith("menu:"))
async def menu_handler(callback: CallbackQuery):
    action = callback.data.split(":", maxsplit=1)[1]
    chat_id = callback.message.chat.id

    if action == "main":
        await show_start_screen(callback.message, as_edit=True)
        await callback.answer()
        return

    if action == "catalog":
        user = callback.from_user
        u, _ = get_or_create_user_data(user.id, user.username)

        if not has_active_subscription(u):
            await show_catalog_locked_screen(callback)
            return

        cfg = UI_SCREENS.get("catalog_root", {})
        text = cfg.get("caption", "")
        photo = get_screen_image("catalog_root")

        await callback.message.edit_media(
            InputMediaPhoto(media=photo, caption=text),
            reply_markup=catalog_root_keyboard(),
        )

        LAST_BOT_MESSAGE[chat_id] = callback.message.message_id
        await callback.answer()
        return

    if action == "payment":
        await show_payment_screen(callback, extra_text=None)
        return

    if action == "profile":
        user = callback.from_user
        u, _ = get_or_create_user_data(user.id, user.username)

        username = u.username
        user_link = f"tg://resolve?domain={username}"
        user_link_html = f'<a href="{user_link}">{username}</a>'

        if has_active_subscription(u):
            now = now_moscow()
            delta = u.subscription_expires_at - now
            remaining_days = max(delta.total_seconds() / 86400, 0.0)
            tariff_block = (
                "<b>Статус : Подписка Активна\n</b>"
                f"<b>Окончание : {format_expiry(u.subscription_expires_at)}\n</b>"
                f"<b>Осталось примерно : {remaining_days:.1f} Суток\n</b>"
            )
        else:
            tariff_block = "<b>Статус : Не активна\n</b>"

        profile_text = (
            f"<b>Пользователь : {user_link_html}\n\n</b>"
            f"{tariff_block}\n"
            f"<b>Пригласить друга : {u.ref_link}\n</b>"
            f"<b>Приглашено друзей : {u.friends_invited}</b>"
        )

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="Сменить тариф", callback_data="profile:change_tariff"),
                    InlineKeyboardButton(text="Поддержка", url="https://t.me/apz1d"),
                ],
                [
                    InlineKeyboardButton(text="Отключить автоплатеж", callback_data="profile:disable_auto"),
                ],
                [
                    InlineKeyboardButton(text="Главное меню", callback_data="menu:main"),
                ],
            ]
        )

        photo = get_screen_image("profile")

        await callback.message.edit_media(
            InputMediaPhoto(media=photo, caption=profile_text),
            reply_markup=keyboard,
        )

        LAST_BOT_MESSAGE[chat_id] = callback.message.message_id
        await callback.answer()
        return

    await callback.answer()


@dp.callback_query(F.data.startswith("catalog_category:"))
async def catalog_category_handler(callback: CallbackQuery):
    category = callback.data.split(":", maxsplit=1)[1]
    await show_category_screen(callback, category)


@dp.callback_query(F.data.startswith("material_list:"))
async def material_list_handler(callback: CallbackQuery):
    _, category, subcategory = callback.data.split(":", maxsplit=2)
    await show_material_page(callback, category, subcategory, index=1)


@dp.callback_query(F.data.startswith("material_page:"))
async def material_page_handler(callback: CallbackQuery):
    _, category, subcategory, index_str = callback.data.split(":", maxsplit=3)
    index = int(index_str)
    await show_material_page(callback, category, subcategory, index)


# ====================== СОЗДАНИЕ ПЛАТЕЖА В YOOKASSA ======================

@dp.callback_query(F.data.startswith("pay:"))
async def payment_create_handler(callback: CallbackQuery):
    code = callback.data.split(":", maxsplit=1)[1]
    info = TARIFFS.get(code)

    if not info:
        await callback.answer("Неизвестный тариф", show_alert=True)
        return

    user = callback.from_user
    u, _ = get_or_create_user_data(user.id, user.username)

    if not (YOOKASSA_SHOP_ID and YOOKASSA_SECRET_KEY):
        await callback.answer("Оплата временно недоступна.", show_alert=True)
        return

    auto_renew_tariff = info["renew_tariff"] if info.get("auto_renew") else ""

    payment_data = {
        "amount": {"value": info["amount"], "currency": "RUB"},
        "capture": True,
        "description": f"Подписка {info['title']} (user {u.user_id})",
        "metadata": {
            "user_id": u.user_id,
            "tariff": code,
            "auto_renew_tariff": auto_renew_tariff,
        },
        "confirmation": {
            "type": "redirect",
            "return_url": f"https://t.me/{BOT_USERNAME}"
        },
    }

    if auto_renew_tariff:
        payment_data["save_payment_method"] = True

    try:
        payment = Payment.create(payment_data)
    except Exception:
        logging.exception("YooKassa payment create error")
        await callback.answer("Ошибка при создании платежа. Попробуйте позже.", show_alert=True)
        return

    confirmation = payment.confirmation
    confirmation_url = getattr(confirmation, "confirmation_url", None)

    if not confirmation_url:
        await callback.answer("Ошибка при создании ссылки на оплату.", show_alert=True)
        return

    await callback.message.answer(
        f"🔗 <b>Оплата тарифа: {info['title']}</b>\n"
        "Нажмите кнопку ниже, чтобы перейти к оплате:",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Оплатить", url=confirmation_url)],
                [InlineKeyboardButton(text="Главное меню", callback_data="menu:main")],
            ]
        ),
    )

    await callback.answer()


# ====================== ПРОФИЛЬ: СМЕНА / ОТКЛЮЧЕНИЕ ======================

@dp.callback_query(F.data.startswith("profile:"))
async def profile_actions_handler(callback: CallbackQuery):
    action = callback.data.split(":", maxsplit=1)[1]
    user = callback.from_user
    u, _ = get_or_create_user_data(user.id, user.username)

    if action == "change_tariff":
        if has_active_subscription(u):
            now = now_moscow()
            delta = u.subscription_expires_at - now
            remaining_days = max(delta.total_seconds() / 86400, 0.0)

            text = (
                "<b>🤍 Для смены тарифа, сначала отключите текущий.\n\n</b>"
                f"<b>Ваша подписка активна до : {format_expiry(u.subscription_expires_at)}\n</b>"
                f"<b>Это примерно {remaining_days:.1f} Cуток.\n\n</b>"
                "<b>Нажмите на кнопку, чтобы поменять тариф 👇</b>"
            )
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="Поменять тариф", callback_data="profile:change_tariff_confirm")],
                    [InlineKeyboardButton(text="Главное меню", callback_data="menu:main")],
                ]
            )

            photo = get_screen_image("profile_change_tariff")

            await callback.message.edit_media(
                InputMediaPhoto(media=photo, caption=text),
                reply_markup=keyboard,
            )
            await callback.answer()
            return
        else:
            extra = (
                "<b>К сожалению, у вас нет активной подписки :(. </b>\n"
                "Вы можете пригласить друзей, чтобы получить сутки бесплатно, "
                "либо оплатить подписку ниже !"
            )
            await show_payment_screen(callback, extra_text=extra)
            return

    if action == "change_tariff_confirm":
        text = (
            "<b>🤍 Внимание! При отключении — доступ к каталогу будет закрыт.\n\n</b>"
            "<b>Отключаем ?</b>"
        )
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Главное меню", callback_data="menu:main")],
                [InlineKeyboardButton(text="Да, закрыть доступ", callback_data="profile:disable_confirm")],
            ]
        )

        photo = get_screen_image("profile_disable_confirm")

        await callback.message.edit_media(
            InputMediaPhoto(media=photo, caption=text),
            reply_markup=keyboard,
        )
        await callback.answer()
        return

    if action == "disable_auto":
        if not has_active_subscription(u):
            extra = (
                "<b>К сожалению, у вас нет активной подписки.</b>\n\n"
                "<b>Вы можете приобрести её ниже ! 🤍</b>"
            )
            await show_payment_screen(callback, extra_text=extra)
            return

        text = (
            "<b>🤍 Внимание ! При отключении — доступ к каталогу будет закрыт.</b>\n\n"
            "<b>Отключаем ?</b>"
        )
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Главное меню", callback_data="menu:main")],
                [InlineKeyboardButton(text="Да, закрыть доступ", callback_data="profile:disable_confirm")],
            ]
        )

        photo = get_screen_image("profile_disable_confirm")

        await callback.message.edit_media(
            InputMediaPhoto(media=photo, caption=text),
            reply_markup=keyboard,
        )
        await callback.answer()
        return

    if action == "disable_confirm":
        # Сбрасываем подписку и автопродление
        u.subscription_expires_at = None
        u.auto_renew_tariff = None
        save_users_to_file()

        text = (
            "<b>Подписка отключена.</b>\n\n"
            "<b>Доступ к каталогу закрыт.</b>\n"
            "Вы можете снова оформить подписку в разделе «Оплата» "
            "или пригласив друзей."
        )

        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Оплата", callback_data="menu:payment")],
                [InlineKeyboardButton(text="Главное меню", callback_data="menu:main")],
            ]
        )

        photo = get_screen_image("profile_disable_confirm")

        await callback.message.edit_media(
            InputMediaPhoto(media=photo, caption=text),
            reply_markup=keyboard,
        )

        LAST_BOT_MESSAGE[callback.message.chat.id] = callback.message.message_id
        await callback.answer()
        return

    await callback.answer()


# ====================== FASTAPI STARTUP ======================

@app.on_event("startup")
async def on_startup():
    load_users_from_file()
    await bot.delete_webhook(drop_pending_updates=True)

    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Перезапустить бота"),
            BotCommand(command="menu", description="Главное меню"),
        ]
    )

    asyncio.create_task(dp.start_polling(bot))
    asyncio.create_task(billing_worker())


# ====================== ЗАПУСК ЛОКАЛЬНО ======================

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
