#!/usr/bin/env python3
"""Telegram storefront with manual payment review and transparent product details.

The included launcher is a visual preview only. It does not modify HWID,
hardware identifiers, Windows settings, game files, or anti-cheat software.
"""

from __future__ import annotations

import html
import json
import logging
import mimetypes
import os
import sqlite3
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
FILES_DIR = BASE_DIR / "files"


def load_env(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env(BASE_DIR / ".env")

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", "").split(",")
    if value.strip().isdigit()
}
PRICE = int(os.getenv("PRODUCT_PRICE", "400"))
TITLE = os.getenv("PRODUCT_TITLE", "Game Spoofer — визуальный лаунчер")
PAYMENT_DETAILS = os.getenv(
    "PAYMENT_DETAILS",
    "Реквизиты ещё не настроены. Напишите администратору.",
)
SUPPORT_CONTACT = os.getenv("SUPPORT_CONTACT", "@your_username")
DB_PATH = BASE_DIR / os.getenv("DATABASE_FILE", "orders.sqlite3")
DELIVERY_PATH = BASE_DIR / os.getenv(
    "DELIVERY_FILE", "files/GameSpooferLauncher.zip"
)
if not DELIVERY_PATH.is_absolute():
    DELIVERY_PATH = BASE_DIR / DELIVERY_PATH

if not TOKEN:
    raise SystemExit("Не задан BOT_TOKEN. Скопируйте .env.example в .env и заполните настройки.")
if not ADMIN_IDS:
    raise SystemExit("Не задан ADMIN_IDS. Укажите Telegram ID администратора в .env.")

API_URL = f"https://api.telegram.org/bot{TOKEN}/"
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
log = logging.getLogger("telegram-store")


def api_call(method: str, data: dict | None = None, upload: Path | None = None) -> dict:
    data = data or {}
    if upload is None:
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            API_URL + method,
            data=payload,
            headers={"Content-Type": "application/json"},
        )
    else:
        boundary = "----TelegramBot" + uuid.uuid4().hex
        chunks: list[bytes] = []
        for key, value in data.items():
            chunks.append(f"--{boundary}\r\n".encode())
            chunks.append(
                f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode()
            )
            chunks.append(str(value).encode("utf-8"))
            chunks.append(b"\r\n")

        mime = mimetypes.guess_type(upload.name)[0] or "application/octet-stream"
        chunks.append(f"--{boundary}\r\n".encode())
        chunks.append(
            f'Content-Disposition: form-data; name="document"; filename="{upload.name}"\r\n'.encode()
        )
        chunks.append(f"Content-Type: {mime}\r\n\r\n".encode())
        chunks.append(upload.read_bytes())
        chunks.append(b"\r\n")
        chunks.append(f"--{boundary}--\r\n".encode())
        request = urllib.request.Request(
            API_URL + method,
            data=b"".join(chunks),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )

    try:
        with urllib.request.urlopen(request, timeout=70) as response:
            result = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Telegram API {method}: HTTP {exc.code}: {details}") from exc
    except Exception as exc:
        raise RuntimeError(f"Telegram API {method}: {exc}") from exc

    if not result.get("ok"):
        raise RuntimeError(f"Telegram API {method}: {result}")
    return result.get("result", {})


def send_message(chat_id: int, text: str, keyboard: dict | None = None) -> None:
    data = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if keyboard:
        data["reply_markup"] = keyboard
    api_call("sendMessage", data)


def answer_callback(callback_id: str, text: str = "") -> None:
    try:
        api_call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})
    except Exception:
        log.exception("Не удалось ответить на callback")


def send_file(chat_id: int, path: Path, caption: str) -> None:
    if not path.is_file():
        raise FileNotFoundError(f"Не найден файл выдачи: {path}")
    api_call("sendDocument", {"chat_id": chat_id, "caption": caption}, upload=path)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def db() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT NOT NULL DEFAULT '',
                full_name TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_orders_user_status ON orders(user_id, status)"
        )


def get_order(order_id: int):
    with db() as connection:
        return connection.execute(
            "SELECT * FROM orders WHERE id = ?", (order_id,)
        ).fetchone()


def active_order(user_id: int):
    with db() as connection:
        return connection.execute(
            """
            SELECT * FROM orders
            WHERE user_id = ? AND status IN ('awaiting_payment', 'retry', 'review')
            ORDER BY id DESC LIMIT 1
            """,
            (user_id,),
        ).fetchone()


def make_order(user_id: int, username: str, full_name: str) -> int:
    stamp = now()
    with db() as connection:
        cursor = connection.execute(
            """
            INSERT INTO orders(user_id, username, full_name, status, created_at, updated_at)
            VALUES (?, ?, ?, 'awaiting_payment', ?, ?)
            """,
            (user_id, username, full_name, stamp, stamp),
        )
        return int(cursor.lastrowid)


def set_status(order_id: int, status: str) -> None:
    with db() as connection:
        connection.execute(
            "UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
            (status, now(), order_id),
        )


def menu_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [{"text": "🛒 Купить — 400 ₽", "callback_data": "buy"}],
            [
                {"text": "ℹ️ О товаре", "callback_data": "info"},
                {"text": "💬 Поддержка", "callback_data": "support"},
            ],
        ]
    }


def info_text() -> str:
    return (
        f"<b>{html.escape(TITLE)}</b>\n\n"
        f"Стоимость: <b>{PRICE} ₽</b> — бессрочная лицензия.\n\n"
        "В комплект входит визуальный интерфейс лаунчера. "
        "Он не выполняет фактическую подмену HWID и не меняет параметры Windows, "
        "идентификаторы оборудования или файлы игр."
    )


def payment_text(order_id: int) -> str:
    return (
        f"🧾 <b>Заказ №{order_id}</b>\n"
        f"Товар: {html.escape(TITLE)}\n"
        f"К оплате: <b>{PRICE} ₽</b>\n\n"
        f"<b>Реквизиты для перевода:</b>\n{html.escape(PAYMENT_DETAILS)}\n\n"
        "После перевода отправьте сюда фото или PDF подтверждения оплаты. "
        "Администратор проверит поступление средств вручную.\n\n"
        "Не отправляйте CVV, PIN или пароли."
    )


def buy(chat_id: int, user: dict) -> None:
    current = active_order(user["id"])
    if current and current["status"] == "review":
        send_message(
            chat_id,
            f"Заказ №{current['id']} уже передан администратору на проверку. "
            "Пожалуйста, дождитесь решения.",
        )
        return

    if current:
        order_id = current["id"]
    else:
        username = user.get("username", "")
        full_name = " ".join(
            part for part in (user.get("first_name", ""), user.get("last_name", "")) if part
        )
        order_id = make_order(user["id"], username, full_name)

    send_message(chat_id, payment_text(order_id), menu_keyboard())


def notify_admins(order, message: dict) -> None:
    user_id = order["user_id"]
    order_id = order["id"]
    name = html.escape(order["full_name"] or "Без имени")
    username = f"@{html.escape(order['username'])}" if order["username"] else "не указан"
    for admin_id in ADMIN_IDS:
        try:
            api_call(
                "copyMessage",
                {
                    "chat_id": admin_id,
                    "from_chat_id": user_id,
                    "message_id": message["message_id"],
                },
            )
            send_message(
                admin_id,
                (
                    f"💳 <b>Проверка заказа №{order_id}</b>\n"
                    f"Покупатель: {name}\n"
                    f"Username: {username}\n"
                    f"Telegram ID: <code>{user_id}</code>\n"
                    f"Сумма: <b>{PRICE} ₽</b>\n\n"
                    "Сверьте фактическое поступление средств в банковском приложении."
                ),
                {
                    "inline_keyboard": [[
                        {"text": "✅ Принять и выдать", "callback_data": f"approve:{order_id}"},
                        {"text": "❌ Отклонить", "callback_data": f"reject:{order_id}"},
                    ]]
                },
            )
        except Exception:
            log.exception("Не удалось отправить заказ администратору %s", admin_id)


def handle_proof(message: dict) -> None:
    user = message["from"]
    chat_id = message["chat"]["id"]
    current = active_order(user["id"])

    if not current:
        send_message(
            chat_id,
            "Сначала оформите заказ кнопкой «Купить», затем отправьте подтверждение оплаты.",
            menu_keyboard(),
        )
        return
    if current["status"] == "review":
        send_message(chat_id, f"Заказ №{current['id']} уже находится на проверке.")
        return

    set_status(current["id"], "review")
    order = get_order(current["id"])
    send_message(
        chat_id,
        f"✅ Подтверждение получено. Заказ №{current['id']} отправлен администратору на проверку.",
    )
    notify_admins(order, message)


def handle_text(message: dict) -> None:
    user = message.get("from", {})
    chat_id = message.get("chat", {}).get("id")
    if not user or chat_id is None:
        return

    text = (message.get("text") or "").strip()
    first_token = text.split(maxsplit=1)[0] if text else ""
    command = first_token.split("@", 1)[0].lower()

    if command in ("/start", "/menu"):
        send_message(
            chat_id,
            "👋 Добро пожаловать!\n\n" + info_text() + "\n\nВыберите действие:",
            menu_keyboard(),
        )
        return

    # Администратор тоже должен получать ответ на /start и /menu.
    # Остальные обычные сообщения администратора не обрабатываем.
    if user["id"] in ADMIN_IDS:
        return

    if command == "/help":
        send_message(
            chat_id,
            "Для покупки нажмите «Купить», переведите указанную сумму и отправьте чек "
            "фотографией или PDF. Проверка выполняется администратором вручную.",
            menu_keyboard(),
        )
        return
    if command == "/cancel":
        current = active_order(user["id"])
        if current and current["status"] in ("awaiting_payment", "retry"):
            set_status(current["id"], "cancelled")
            send_message(chat_id, "Заказ отменён.", menu_keyboard())
        else:
            send_message(chat_id, "Нет заказа, который можно отменить.")
        return
    if text:
        current = active_order(user["id"])
        if current and current["status"] in ("awaiting_payment", "retry"):
            send_message(chat_id, "Отправьте подтверждение оплаты фотографией или PDF-документом.")
        else:
            send_message(chat_id, "Выберите действие в меню.", menu_keyboard())


def handle_callback(query: dict) -> None:
    callback_id = query["id"]
    data = query.get("data", "")
    message = query.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    user = query.get("from", {})
    user_id = user.get("id")

    if data == "buy" and chat_id is not None:
        answer_callback(callback_id)
        buy(chat_id, user)
        return
    if data == "info" and chat_id is not None:
        answer_callback(callback_id)
        send_message(chat_id, info_text(), menu_keyboard())
        return
    if data == "support" and chat_id is not None:
        answer_callback(callback_id)
        send_message(chat_id, f"По вопросам заказа: {html.escape(SUPPORT_CONTACT)}", menu_keyboard())
        return

    if data.startswith("retry:") and chat_id is not None:
        answer_callback(callback_id)
        send_message(chat_id, "Отправьте новое фото или PDF подтверждения оплаты.")
        return

    if data.startswith(("approve:", "reject:")):
        if user_id not in ADMIN_IDS:
            answer_callback(callback_id, "Недостаточно прав.")
            return
        action, raw_id = data.split(":", 1)
        if not raw_id.isdigit():
            answer_callback(callback_id, "Некорректный номер заказа.")
            return
        order_id = int(raw_id)
        order = get_order(order_id)
        if not order or order["status"] != "review":
            answer_callback(callback_id, "Заказ уже обработан или не найден.")
            return

        if action == "reject":
            set_status(order_id, "retry")
            answer_callback(callback_id, "Заказ отклонён.")
            send_message(
                order["user_id"],
                f"❌ Оплата по заказу №{order_id} не подтверждена. "
                "Проверьте перевод и отправьте подтверждение повторно.",
                {
                    "inline_keyboard": [[
                        {"text": "📎 Отправить чек повторно", "callback_data": f"retry:{order_id}"}
                    ]]
                },
            )
            if chat_id:
                send_message(chat_id, f"Заказ №{order_id} отклонён. Покупатель может отправить чек повторно.")
            return

        answer_callback(callback_id, "Оплата одобрена, отправляю файл.")
        try:
            set_status(order_id, "delivering")
            send_file(
                order["user_id"],
                DELIVERY_PATH,
                "Ваш файл лаунчера. Это визуальный интерфейс-превью; он не изменяет HWID или системные параметры.",
            )
            set_status(order_id, "delivered")
            if chat_id:
                send_message(chat_id, f"✅ Заказ №{order_id}: файл успешно отправлен покупателю.")
        except Exception as exc:
            log.exception("Ошибка выдачи заказа №%s", order_id)
            set_status(order_id, "review")
            if chat_id:
                send_message(chat_id, f"Не удалось выдать файл по заказу №{order_id}: {html.escape(str(exc))}")
        return

    answer_callback(callback_id)


def ensure_delivery_file() -> None:
    if DELIVERY_PATH.is_file():
        return
    source = FILES_DIR / "launcher_demo.py"
    if not source.is_file():
        raise FileNotFoundError(f"Не найден файл лаунчера: {source}")
    DELIVERY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(DELIVERY_PATH, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(source, arcname="GameSpooferLauncher.py")


def prepare_polling() -> None:
    """Проверить токен и подготовить Telegram Bot API к long polling."""
    bot = api_call("getMe")
    username = bot.get("username") or "без username"
    log.info("Подключение к Telegram успешно: @%s (bot_id=%s)", username, bot.get("id"))

    webhook_info = api_call("getWebhookInfo")
    webhook_url = webhook_info.get("url") or ""
    if webhook_url:
        # Не удаляем ожидающие обновления: они будут обработаны через polling.
        api_call("deleteWebhook", {"drop_pending_updates": False})
        log.warning("Обнаружен webhook; он отключён для работы long polling.")

    log.info("Long polling готов к приёму сообщений.")


def main() -> None:
    init_db()
    ensure_delivery_file()
    prepare_polling()
    log.info("Бот запущен. Администраторы: %s", sorted(ADMIN_IDS))
    offset = None

    while True:
        try:
            params = {"timeout": 45, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                params["offset"] = offset
            updates = api_call("getUpdates", params)

            if updates:
                log.info("Получено обновлений Telegram: %d", len(updates))

            for update in updates:
                offset = update["update_id"] + 1
                try:
                    if "callback_query" in update:
                        handle_callback(update["callback_query"])
                    elif "message" in update:
                        message = update["message"]
                        message_text = (message.get("text") or "").strip()
                        if message_text.startswith("/"):
                            command = message_text.split(maxsplit=1)[0].split("@", 1)[0]
                            sender_id = (message.get("from") or {}).get("id")
                            log.info("Получена команда %s от user_id=%s", command, sender_id)

                        if message.get("photo") or message.get("document"):
                            handle_proof(message)
                        else:
                            handle_text(message)
                except Exception:
                    log.exception("Ошибка обработки update_id=%s", update.get("update_id"))
        except KeyboardInterrupt:
            log.info("Остановка бота.")
            break
        except Exception as exc:
            if "terminated by other getUpdates request" in str(exc):
                log.critical(
                    "Telegram сообщил о конфликте long polling: запущено несколько "
                    "экземпляров бота с одним токеном. Оставьте только один worker."
                )
                raise SystemExit(1)
            log.exception("Ошибка long polling; повтор через 3 секунды.")
            time.sleep(3)

if __name__ == "__main__":
    main()
