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
TITLE = os.getenv("PRODUCT_TITLE", "Game Spoofer")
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


def edit_message(chat_id: int, message_id: int, text: str, keyboard: dict | None = None) -> None:
    data = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
    }
    if keyboard:
        data["reply_markup"] = keyboard
    try:
        api_call("editMessageText", data)
    except Exception:
        log.exception("Не удалось отредактировать сообщение")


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
            WHERE user_id = ? AND status IN ('awaiting_payment', 'retry', 'review', 'delivering')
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


# ============================================================
# KEYBOARDS
# ============================================================

def main_menu_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [{"text": "Spoofer + Казик", "callback_data": "product"}],
            [{"text": "💬 Поддержка", "callback_data": "support"}],
        ]
    }


def product_keyboard() -> dict:
    return {
        "inline_keyboard": [
            [{"text": f"{PRICE} р - навсегда", "callback_data": "buy"}],
            [{"text": "⬅️ Назад", "callback_data": "menu"}],
        ]
    }


def payment_keyboard(order_id: int) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "❌ Отмена", "callback_data": f"cancel:{order_id}"},
                {"text": "✅ Отправил", "callback_data": f"sent:{order_id}"},
            ]
        ]
    }


def review_keyboard(order_id: int) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Принять и выдать", "callback_data": f"approve:{order_id}"},
                {"text": "❌ Отклонить", "callback_data": f"reject:{order_id}"},
            ]
        ]
    }


def retry_keyboard(order_id: int) -> dict:
    return {
        "inline_keyboard": [
            [{"text": "📎 Отправить повторно", "callback_data": f"retry:{order_id}"}],
            [{"text": "⬅️ В меню", "callback_data": "menu"}],
        ]
    }


# ============================================================
# TEXTS
# ============================================================

def main_menu_text() -> str:
    return (
        "👋 <b>Добро пожаловать в магазин!</b>\n\n"
        "В комплект входит:\n"
        "• 🛡 <b>Spoofer</b> — обход блокировок по железу\n"
        "• 🎰 <b>Инструкция по заработку в казино в Rob Run</b> (рабочий метод)\n\n"
        "Выберите товар:"
    )


def product_text() -> str:
    return (
        "📦 <b>Spoofer + Казик</b>\n\n"
        "В комплект входит:\n"
        "• 🛡 <b>Spoofer</b> — обход блокировок по железу\n"
        "• 🎰 <b>Инструкция по заработку в казино в Rob Run</b> (рабочий метод)\n\n"
        "Выберите тариф:"
    )


def payment_text(order_id: int) -> str:
    return (
        f"🧾 <b>Заказ №{order_id}</b>\n"
        f"Товар: <b>Spoofer + Казик</b>\n"
        f"Сумма: <b>{PRICE} ₽</b> — навсегда\n\n"
        f"<b>Номер карты для оплаты:</b>\n<code>{html.escape(PAYMENT_DETAILS)}</code>\n\n"
        "Переведите указанную сумму на карту, затем нажмите кнопку <b>«Отправил»</b>.\n\n"
        "Если передумали — нажмите <b>«Отмена»</b>."
    )


def review_text(order_id: int) -> str:
    return (
        f"⏳ <b>Заказ №{order_id} отправлен на проверку.</b>\n\n"
        "Пожалуйста, ожидайте подтверждения оплаты администратором.\n"
        "Как только оплата будет подтверждена, товар автоматически придёт в этот чат."
    )


# ============================================================
# HANDLERS
# ============================================================

def start_order(chat_id: int, user: dict) -> None:
    current = active_order(user["id"])

    if current:
        status = current["status"]
        order_id = current["id"]
        if status == "review":
            send_message(chat_id, review_text(order_id))
            return
        if status in ("awaiting_payment", "retry"):
            send_message(chat_id, payment_text(order_id), payment_keyboard(order_id))
            return

    username = user.get("username", "")
    full_name = " ".join(
        part for part in (user.get("first_name", ""), user.get("last_name", "")) if part
    )
    order_id = make_order(user["id"], username, full_name)
    send_message(chat_id, payment_text(order_id), payment_keyboard(order_id))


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
                    "Сверьте фактическое поступление средств и нажмите кнопку."
                ),
                review_keyboard(order_id),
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
            "Сначала оформите заказ — нажмите /start и выберите товар.",
            main_menu_keyboard(),
        )
        return
    if current["status"] == "review":
        send_message(chat_id, f"Заказ №{current['id']} уже на проверке.")
        return
    if current["status"] not in ("awaiting_payment", "retry"):
        send_message(chat_id, "Сейчас нечего подтверждать. Нажмите /start.", main_menu_keyboard())
        return

    set_status(current["id"], "review")
    order = get_order(current["id"])
    send_message(chat_id, review_text(current["id"]))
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
        send_message(chat_id, main_menu_text(), main_menu_keyboard())
        return

    if user["id"] in ADMIN_IDS:
        return

    if command == "/help":
        send_message(
            chat_id,
            "Нажмите /start → выберите «Spoofer + Казик» → выберите тариф → "
            "оплатите по реквизитам → нажмите «Отправил». После проверки товар придёт в чат.",
            main_menu_keyboard(),
        )
        return

    if command == "/cancel":
        current = active_order(user["id"])
        if current and current["status"] in ("awaiting_payment", "retry"):
            set_status(current["id"], "cancelled")
            send_message(chat_id, "Заказ отменён.", main_menu_keyboard())
        else:
            send_message(chat_id, "Нет активного заказа.", main_menu_keyboard())
        return

    # Любое обычное сообщение во время ожидания оплаты — подсказка
    current = active_order(user["id"])
    if current and current["status"] in ("awaiting_payment", "retry"):
        send_message(
            chat_id,
            "Оплатите по реквизитам выше и нажмите <b>«Отправил»</b>. "
            "Либо <b>«Отмена»</b>.",
            payment_keyboard(current["id"]),
        )
    else:
        send_message(chat_id, "Выберите действие в меню.", main_menu_keyboard())


def handle_callback(query: dict) -> None:
    callback_id = query["id"]
    data = query.get("data", "")
    message = query.get("message", {})
    chat_id = message.get("chat", {}).get("id")
    message_id = message.get("message_id")
    user = query.get("from", {})
    user_id = user.get("id")

    # ---------- USER FLOW ----------

    if data == "menu" and chat_id is not None:
        answer_callback(callback_id)
        send_message(chat_id, main_menu_text(), main_menu_keyboard())
        return

    if data == "product" and chat_id is not None:
        answer_callback(callback_id)
        send_message(chat_id, product_text(), product_keyboard())
        return

    if data == "support" and chat_id is not None:
        answer_callback(callback_id)
        send_message(chat_id, f"По вопросам заказа: {html.escape(SUPPORT_CONTACT)}", main_menu_keyboard())
        return

    if data == "buy" and chat_id is not None:
        answer_callback(callback_id)
        start_order(chat_id, user)
        return

    if data.startswith("cancel:"):
        answer_callback(callback_id)
        raw_id = data.split(":", 1)[1]
        if not raw_id.isdigit():
            return
        order_id = int(raw_id)
        order = get_order(order_id)
        if not order or order["user_id"] != user_id:
            return
        if order["status"] in ("awaiting_payment", "retry"):
            set_status(order_id, "cancelled")
            send_message(chat_id, "Заказ отменён.", main_menu_keyboard())
        return

    if data.startswith("sent:"):
        answer_callback(callback_id)
        raw_id = data.split(":", 1)[1]
        if not raw_id.isdigit():
            return
        order_id = int(raw_id)
        order = get_order(order_id)
        if not order or order["user_id"] != user_id:
            return
        if order["status"] not in ("awaiting_payment", "retry"):
            send_message(chat_id, f"Заказ №{order_id} уже в обработке.", main_menu_keyboard())
            return

        set_status(order_id, "review")
        send_message(chat_id, review_text(order_id))

        # уведомляем админов с указанием, что платёж ещё нужно проверить
        for admin_id in ADMIN_IDS:
            try:
                send_message(
                    admin_id,
                    (
                        f"💳 <b>Заказ №{order_id} — ожидает подтверждения оплаты</b>\n"
                        f"Покупатель: {html.escape(order['full_name'] or 'Без имени')}\n"
                        f"Username: {'@' + html.escape(order['username']) if order['username'] else 'не указан'}\n"
                        f"Telegram ID: <code>{order['user_id']}</code>\n"
                        f"Сумма: <b>{PRICE} ₽</b>\n\n"
                        "Проверьте поступление средств в банке и нажмите кнопку."
                    ),
                    review_keyboard(order_id),
                )
            except Exception:
                log.exception("Не удалось уведомить админа %s", admin_id)
        return

    if data.startswith("retry:"):
        answer_callback(callback_id)
        raw_id = data.split(":", 1)[1]
        if not raw_id.isdigit():
            return
        order_id = int(raw_id)
        order = get_order(order_id)
        if not order or order["user_id"] != user_id:
            return
        if order["status"] != "retry":
            send_message(chat_id, "Заказ уже обработан.", main_menu_keyboard())
            return
        send_message(chat_id, payment_text(order_id), payment_keyboard(order_id))
        return

    # ---------- ADMIN FLOW ----------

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
                f"❌ Оплата по заказу №{order_id} не подтверждена.\n"
                "Проверьте перевод и отправьте подтверждение повторно.",
                retry_keyboard(order_id),
            )
            if chat_id:
                send_message(chat_id, f"Заказ №{order_id} отклонён.")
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
                send_message(chat_id, f"✅ Заказ №{order_id}: файл отправлен покупателю.")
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
    bot = api_call("getMe")
    username = bot.get("username") or "без username"
    log.info("Подключение к Telegram успешно: @%s (bot_id=%s)", username, bot.get("id"))

    webhook_info = api_call("getWebhookInfo")
    webhook_url = webhook_info.get("url") or ""
    if webhook_url:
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
