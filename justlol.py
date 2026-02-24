"""
Telegram Spin Bot (Python, pyTelegramBotAPI)

Особенности:
- кнопка "🎰 Крутить" — выпадает случайное изображение с параметрами
- админ-меню (owners/admins): добавить/изменить/удалить изображение, настроить задержку
- owner-only: добавление/удаление админов (сохраняются в data.json)
- сохранение изображений в безопасной папке пользователя
- safe DM: бот пытается открыть диалог в личке и только если это получилось — ждёт ответа (pending)
- хендлер для фото/документов, который работает, если пользователь в pending
"""

import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton
import json
import os
import time
import random
from functools import wraps
from pathlib import Path
import traceback

# ---------------- CONFIG ----------------
TOKEN = "8647741451:AAHmaHoz6QZ0fhbpaYbXQFXn_awCu_uuDK8"
OWNERS = [6537760364, 8390773947]  # владельцы/создатели
COOLDOWN_DEFAULT = 10  # секунд
# ----------------------------------------

# безопасная папка для данных в профиле пользователя
BASE_DIR = Path.home() / ".telegram_spin_bot"
DATA_FILE = BASE_DIR / "data.json"
IMAGES_DIR = BASE_DIR / "images"

def ensure_dirs():
    try:
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        return True
    except Exception as e:
        print("WARN: cannot create data dirs:", e)
        traceback.print_exc()
        return False

DATA_DIR_AVAILABLE = ensure_dirs()

bot = telebot.TeleBot(TOKEN)

# pending state in-memory: pending[user_id] = {"action": "...", "temp": {...}, "ctx_chat": chat_id}
pending = {}

# --- Data load/save ---
def load_data():
    if not DATA_FILE.exists():
        data = {
            "images": {},  # id -> {"file_id":..., "file_path":..., "level": int, "atk": int, "def": int}
            "next_image_id": 1,
            "cooldown": COOLDOWN_DEFAULT,
            "last_spin": {},  # chat_id -> timestamp
            "admins": []  # list of admin user ids
        }
        save_data(data)
        return data
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print("WARN: failed to read data.json, using fresh structure:", e)
        traceback.print_exc()
        return {
            "images": {},
            "next_image_id": 1,
            "cooldown": COOLDOWN_DEFAULT,
            "last_spin": {},
            "admins": []
        }

def save_data(data):
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        # log and continue
        print("ERROR: failed to write data.json:", e)
        traceback.print_exc()

data = load_data()
if "admins" not in data:
    data["admins"] = []
    save_data(data)

# --- Helpers ---
def is_owner(user_id):
    try:
        return int(user_id) in [int(x) for x in OWNERS]
    except Exception:
        return False

def is_admin(user_id):
    try:
        uid = int(user_id)
    except Exception:
        return False
    if uid in [int(x) for x in OWNERS]:
        return True
    if uid in [int(x) for x in data.get("admins", [])]:
        return True
    return False

def admin_only(func):
    @wraps(func)
    def wrapper(message, *args, **kwargs):
        user_id = message.from_user.id
        if not is_admin(user_id):
            bot.reply_to(message, "❌ У вас нет прав администратора.")
            return
        return func(message, *args, **kwargs)
    return wrapper

def safe_send_dm(user_id, text, **kwargs):
    """
    Попытка отправить личное сообщение пользователю.
    Возвращает True если успешно, False если нет.
    """
    try:
        bot.send_message(user_id, text, **kwargs)
        return True
    except Exception as e:
        # не падаем, логируем
        print(f"WARN: can't DM {user_id}: {e}")
        return False

# --- UI Keyboards ---
def main_keyboard(user_id):
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("🎰 Крутить", callback_data="spin"))
    if is_admin(user_id):
        kb.add(InlineKeyboardButton("⚙️ Админ", callback_data="admin_menu"))
    return kb

def admin_menu_keyboard(user_id=None):
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("➕ Добавить изображение", callback_data="admin_add"),
        InlineKeyboardButton("🖼️ Изменить изображение", callback_data="admin_edit")
    )
    kb.add(
        InlineKeyboardButton("🗑️ Удалить изображение", callback_data="admin_delete"),
        InlineKeyboardButton("⏱️ Задержка (cooldown)", callback_data="admin_cooldown")
    )
    if user_id is not None and is_owner(user_id):
        kb.add(InlineKeyboardButton("🔐 Creator", callback_data="admin_creator"))
    kb.add(InlineKeyboardButton("❌ Закрыть", callback_data="admin_close"))
    return kb

def images_list_keyboard(prefix="img_"):
    kb = InlineKeyboardMarkup()
    for img_id, info in data["images"].items():
        lvl = info.get("level", "?")
        atk = info.get("atk", "?")
        deff = info.get("def", "?")
        title = f"ID {img_id} | L{lvl} ⚔{atk} 🛡{deff}"
        kb.add(InlineKeyboardButton(title, callback_data=f"{prefix}{img_id}"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data="admin_menu"))
    return kb

# --- Start ---
@bot.message_handler(commands=["start", "help"])
def start(message):
    kb = main_keyboard(message.from_user.id)
    bot.send_message(message.chat.id, "Привет! Нажми кнопку, чтобы крутить 🎰", reply_markup=kb)

# --- Callback handler ---
@bot.callback_query_handler(func=lambda call: True)
def callback_handler(call):
    user_id = call.from_user.id
    chat_id = call.message.chat.id
    try:
        if call.data == "spin":
            handle_spin(call)
            return

        if call.data == "admin_menu":
            if not is_admin(user_id):
                bot.answer_callback_query(call.id, "Нет доступа")
                return
            bot.edit_message_text("⚙️ Админ меню", chat_id=chat_id, message_id=call.message.message_id, reply_markup=admin_menu_keyboard(user_id))
            return

        # --- ADD image (owner/admin clicks) ---
        if call.data == "admin_add":
            bot.answer_callback_query(call.id)
            # попробуем написать в личку; если не удалось — сообщим
            ok = safe_send_dm(user_id, "✉️ Отправьте изображение (фото или файл).\nЗатем я попрошу ввести уровень, силу и защиту.")
            if not ok:
                bot.answer_callback_query(call.id, "Не могу написать вам в личку. Откройте чат с ботом и нажмите /start, затем повторите действие.")
                return
            # только после успешного DM переводим в pending
            pending[user_id] = {"action": "add", "temp": {}, "ctx_chat": chat_id}
            return

        # --- EDIT menu: show images list in the chat where button pressed ---
        if call.data == "admin_edit":
            if not data["images"]:
                bot.answer_callback_query(call.id, "Нет изображений для редактирования")
                return
            bot.edit_message_text("Выберите изображение для изменения:", chat_id=chat_id, message_id=call.message.message_id, reply_markup=images_list_keyboard(prefix="edit_"))
            return

        if call.data.startswith("edit_"):
            img_id = call.data.split("_", 1)[1]
            if img_id not in data["images"]:
                bot.answer_callback_query(call.id, "Изображение не найдено")
                return
            ok = safe_send_dm(user_id, f"✏️ Редактирование изображения ID {img_id}.\nОтправьте новое изображение или напишите 'skip' чтобы оставить текущее.")
            if not ok:
                bot.answer_callback_query(call.id, "Не могу написать вам в личку. Откройте чат с ботом и нажмите /start, затем повторите действие.")
                return
            pending[user_id] = {"action": "edit", "img_id": img_id, "temp": {}, "ctx_chat": chat_id}
            bot.answer_callback_query(call.id)
            return

        # --- DELETE ---
        if call.data == "admin_delete":
            if not data["images"]:
                bot.answer_callback_query(call.id, "Нет изображений для удаления")
                return
            bot.edit_message_text("Выберите изображение для удаления:", chat_id=chat_id, message_id=call.message.message_id, reply_markup=images_list_keyboard(prefix="del_"))
            return

        if call.data.startswith("del_"):
            img_id = call.data.split("_", 1)[1]
            if img_id not in data["images"]:
                bot.answer_callback_query(call.id, "Изображение не найдено")
                return
            info = data["images"].pop(img_id, None)
            if info:
                fp = info.get("file_path")
                if fp:
                    try:
                        p = Path(fp)
                        if p.exists():
                            p.unlink()
                    except Exception:
                        pass
            save_data(data)
            bot.answer_callback_query(call.id, f"Изображение {img_id} удалено")
            try:
                bot.edit_message_text("⚙️ Админ меню", chat_id=chat_id, message_id=call.message.message_id, reply_markup=admin_menu_keyboard(user_id))
            except Exception:
                pass
            return

        # --- cooldown ---
        if call.data == "admin_cooldown":
            ok = safe_send_dm(user_id, f"⏱ Текущая задержка между спинами: {data.get('cooldown', COOLDOWN_DEFAULT)} секунд.\nОтправьте число секунд для новой задержки.")
            bot.answer_callback_query(call.id)
            if not ok:
                bot.answer_callback_query(call.id, "Не могу написать вам в личку. Откройте чат с ботом и нажмите /start, затем повторите действие.")
                return
            pending[user_id] = {"action": "set_cooldown", "ctx_chat": chat_id}
            return

        if call.data == "admin_close":
            bot.edit_message_text("Закрыто", chat_id=chat_id, message_id=call.message.message_id, reply_markup=None)
            bot.answer_callback_query(call.id)
            return

        # --- creator admin management ---
        if call.data == "admin_creator":
            if not is_owner(user_id):
                bot.answer_callback_query(call.id, "Только создатель может управлять администраторами.")
                return
            kb = InlineKeyboardMarkup(row_width=2)
            kb.add(
                InlineKeyboardButton("➕ Добавить админа", callback_data="creator_add_admin"),
                InlineKeyboardButton("➖ Удалить админа", callback_data="creator_remove_admin")
            )
            kb.add(InlineKeyboardButton("📜 Список админов", callback_data="creator_list_admins"))
            kb.add(InlineKeyboardButton("⬅️ Назад", callback_data="admin_menu"))
            bot.edit_message_text("🔐 Creator — управление администраторами", chat_id=chat_id, message_id=call.message.message_id, reply_markup=kb)
            bot.answer_callback_query(call.id)
            return

        if call.data == "creator_add_admin":
            if not is_owner(user_id):
                bot.answer_callback_query(call.id, "Только создатель.")
                return
            ok = safe_send_dm(user_id, "➕ Отправьте ID пользователя (число) или ответьте на сообщение пользователя в группе, чтобы назначить его админом.")
            bot.answer_callback_query(call.id)
            if not ok:
                bot.answer_callback_query(call.id, "Не могу написать вам в личку. Откройте чат с ботом и нажмите /start.")
                return
            pending[user_id] = {"action": "add_admin", "ctx_chat": chat_id}
            return

        if call.data == "creator_remove_admin":
            if not is_owner(user_id):
                bot.answer_callback_query(call.id, "Только создатель.")
                return
            ok = safe_send_dm(user_id, "➖ Отправьте ID администратора (число) или ответьте на сообщение администратора, чтобы удалить его.\nВНИМАНИЕ: создателя удалить нельзя.")
            bot.answer_callback_query(call.id)
            if not ok:
                bot.answer_callback_query(call.id, "Не могу написать вам в личку. Откройте чат с ботом и нажмите /start.")
                return
            pending[user_id] = {"action": "remove_admin", "ctx_chat": chat_id}
            return

        if call.data == "creator_list_admins":
            if not is_owner(user_id):
                bot.answer_callback_query(call.id, "Только создатель.")
                return
            admins = data.get("admins", [])
            text = "Список администраторов:\n"
            for a in admins:
                text += f"- {a}\n"
            if not admins:
                text += "(пусто)\n"
            text += f"\nСоздатели: {', '.join(str(x) for x in OWNERS)}"
            safe_send_dm(user_id, text)
            bot.answer_callback_query(call.id)
            return

        bot.answer_callback_query(call.id)
    except Exception:
        traceback.print_exc()
        try:
            bot.answer_callback_query(call.id, "Произошла внутренняя ошибка.")
        except Exception:
            pass

# --- Spin handler ---
def handle_spin(call):
    chat_id = call.message.chat.id
    user_id = call.from_user.id
    now = time.time()
    last = data["last_spin"].get(str(chat_id), 0)
    cd = data.get("cooldown", COOLDOWN_DEFAULT)
    remaining = int(last + cd - now)
    if remaining > 0:
        bot.answer_callback_query(call.id, f"Подождите {remaining} с. прежде чем крутить снова.")
        return
    if not data["images"]:
        bot.answer_callback_query(call.id, "Нет доступных изображений. Админ может добавить их через ⚙️.")
        return
    img_id = random.choice(list(data["images"].keys()))
    info = data["images"][img_id]
    caption = f"✨ **Выпало!**\nID: {img_id}\nУровень: {info.get('level','?')}\n⚔ Сила: {info.get('atk','?')}\n🛡 Защита: {info.get('def','?')}"
    try:
        fp = info.get("file_path")
        if fp and Path(fp).exists():
            with open(fp, "rb") as fh:
                bot.send_photo(chat_id, fh, caption=caption, parse_mode="Markdown")
        else:
            bot.send_photo(chat_id, info.get("file_id"), caption=caption, parse_mode="Markdown")
    except Exception:
        try:
            fp = info.get("file_path")
            if fp and Path(fp).exists():
                with open(fp, "rb") as fh:
                    bot.send_document(chat_id, fh, caption=caption, parse_mode="Markdown")
            else:
                bot.send_document(chat_id, info.get("file_id"), caption=caption, parse_mode="Markdown")
        except Exception:
            bot.send_message(chat_id, "Не удалось отправить изображение. Возможно удалено. Удалите и добавьте заново.")
    data["last_spin"][str(chat_id)] = now
    save_data(data)
    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

# --- Photo / Document handler (accept if user in pending expecting file) ---
@bot.message_handler(content_types=["photo", "document"])
def handle_media(message):
    user_id = message.from_user.id
    # quick test: if no pending, reply with nothing (or a short hint)
    if user_id not in pending:
        # Optional: ignore or send a hint
        # bot.reply_to(message, "Если вы хотите добавить картинку как админ — сначала нажмите ⚙️ → Добавить в боте.")
        return

    state = pending[user_id]
    action = state.get("action")

    # Only accept media for add/edit flows
    if action not in ("add", "edit"):
        # If someone uploaded media while in other pending state, ignore
        return

    # extract file_id
    file_id = None
    if message.photo:
        file_id = message.photo[-1].file_id
    elif message.document:
        file_id = message.document.file_id

    if not file_id:
        bot.reply_to(message, "Не удалось получить файл. Попробуйте отправить фото или файл ещё раз.")
        return

    # save to temp and ask for stats
    state.setdefault("temp", {})["file_id"] = file_id
    # optionally attempt to download and save locally now
    fp = None
    if DATA_DIR_AVAILABLE:
        try:
            file_info = bot.get_file(file_id)
            downloaded = bot.download_file(file_info.file_path)
            ext = os.path.splitext(file_info.file_path)[1] or ".jpg"
            # if adding: next_image_id; if editing: use img_id
            if action == "add":
                img_id = str(data.get("next_image_id", 1))
            else:
                img_id = str(state.get("img_id", "tmp"))
            fp = str(IMAGES_DIR / f"{img_id}{ext}")
            with open(fp, "wb") as f:
                f.write(downloaded)
            state["temp"]["file_path"] = fp
        except Exception as e:
            print("WARN: could not save file locally:", e)
            state["temp"]["file_path"] = None

    # ask for level, atk, def
    try:
        bot.send_message(user_id, "Отлично! Теперь отправьте три числа через пробел: уровень, сила, защита. Например: 5 120 80")
    except Exception:
        # fallback to replying in the same chat
        bot.reply_to(message, "Отлично! Теперь отправьте три числа через пробел: уровень, сила, защита. Например: 5 120 80")

# --- Generic message handler for pending steps (numbers, admin IDs, etc.) ---
@bot.message_handler(func=lambda m: True)
def catch_all(message):
    user_id = message.from_user.id
    text = (message.text or "").strip()

    # If user has pending action
    if user_id in pending:
        state = pending[user_id]
        action = state.get("action")

        # ADD image: expect file (handled by media handler) then numbers
        if action == "add":
            # If no file_id in temp yet, we expect user to send media (handled elsewhere)
            if "file_id" not in state.get("temp", {}):
                # remind user
                bot.reply_to(message, "Пожалуйста отправьте изображение (фото или файл).")
                return
            # we have file; expect numbers now
            parts = text.split()
            if len(parts) != 3:
                bot.reply_to(message, "Неверный формат. Отправьте три числа через пробел: уровень, сила, защита")
                return
            try:
                level = int(parts[0]); atk = int(parts[1]); deff = int(parts[2])
            except ValueError:
                bot.reply_to(message, "Пожалуйста используйте числа. Например: 5 120 80")
                return
            img_id = str(data.get("next_image_id", 1))
            # if file_path saved earlier, rename it to actual img_id file name if needed
            fp = state["temp"].get("file_path")
            if fp and Path(fp).exists():
                # if filename contains "tmp" (from earlier), rename
                p = Path(fp)
                ext = p.suffix or ".jpg"
                new_fp = str(IMAGES_DIR / f"{img_id}{ext}")
                try:
                    p.rename(new_fp)
                    fp = new_fp
                except Exception:
                    # if rename failed — keep original fp
                    pass
            data["images"][img_id] = {"file_id": state["temp"]["file_id"], "file_path": fp, "level": level, "atk": atk, "def": deff}
            data["next_image_id"] = int(img_id) + 1
            save_data(data)
            bot.reply_to(message, f"✅ Изображение добавлено. ID {img_id} | L{level} ⚔{atk} 🛡{deff}")
            del pending[user_id]
            return

        # EDIT: either we already got new file (media handler) or user can send 'skip' then numbers
        if action == "edit":
            img_id = state.get("img_id")
            if not img_id or img_id not in data["images"]:
                bot.reply_to(message, "Неверный ID изображения.")
                del pending[user_id]
                return
            # if user sent 'skip' and no numbers — accept skip for file and ask for numbers
            if text.lower() == "skip" and "file_id" not in state.get("temp", {}):
                bot.reply_to(message, "Оставляем текущее изображение. Отправьте три числа: уровень, сила, защита или напишите 'skip' чтобы оставить текущие значения.")
                # mark step so next message will be meta numbers
                state["step"] = "meta"
                return
            # if file provided earlier (media handler put file_id in temp) and user now sends numbers:
            if "file_id" in state.get("temp", {}):
                # expect numbers
                if len(text.split()) != 3:
                    bot.reply_to(message, "Отправьте три числа: уровень, сила, защита или напишите 'skip' чтобы оставить текущие")
                    return
                try:
                    level = int(text.split()[0]); atk = int(text.split()[1]); deff = int(text.split()[2])
                except ValueError:
                    bot.reply_to(message, "Пожалуйста используйте числа. Например: 5 120 80")
                    return
                # if we saved file_path as tmp, rename it to img_id
                fp = state["temp"].get("file_path")
                if fp and Path(fp).exists():
                    p = Path(fp)
                    ext = p.suffix or ".jpg"
                    new_fp = str(IMAGES_DIR / f"{img_id}{ext}")
                    try:
                        p.rename(new_fp)
                        fp = new_fp
                    except Exception:
                        pass
                    data["images"][img_id]["file_path"] = fp
                    data["images"][img_id]["file_id"] = state["temp"]["file_id"]
                else:
                    # only update file_id if provided
                    if "file_id" in state.get("temp", {}):
                        data["images"][img_id]["file_id"] = state["temp"]["file_id"]
                data["images"][img_id]["level"] = level
                data["images"][img_id]["atk"] = atk
                data["images"][img_id]["def"] = deff
                save_data(data)
                bot.reply_to(message, f"✅ Изображение {img_id} обновлено: L{level} ⚔{atk} 🛡{deff}")
                del pending[user_id]
                return
            # if 'meta' step (skip for file), expect numbers now
            if state.get("step") == "meta":
                parts = text.split()
                if len(parts) != 3:
                    bot.reply_to(message, "Отправьте три числа: уровень, сила, защита или напишите 'skip' чтобы оставить текущие")
                    return
                try:
                    level = int(parts[0]); atk = int(parts[1]); deff = int(parts[2])
                except ValueError:
                    bot.reply_to(message, "Пожалуйста используйте числа. Например: 5 120 80")
                    return
                data["images"][img_id]["level"] = level
                data["images"][img_id]["atk"] = atk
                data["images"][img_id]["def"] = deff
                save_data(data)
                bot.reply_to(message, f"✅ Изображение {img_id} обновлено: L{level} ⚔{atk} 🛡{deff}")
                del pending[user_id]
                return
            # otherwise, remind to send media or 'skip'
            bot.reply_to(message, "Отправьте новое изображение либо напишите 'skip' чтобы пропустить, затем отправьте три числа.")
            return

        # set_cooldown
        if action == "set_cooldown":
            try:
                val = int(text)
                if val < 0:
                    raise ValueError
                data["cooldown"] = val
                save_data(data)
                bot.reply_to(message, f"✅ Задержка обновлена: {val} секунд.")
                del pending[user_id]
                return
            except Exception:
                bot.reply_to(message, "Пожалуйста отправьте положительное целое число секунд (например: 10)")
                return

        # add_admin
        if action == "add_admin":
            target_id = None
            if message.reply_to_message:
                target_id = message.reply_to_message.from_user.id
            else:
                t = text
                if t.startswith("@"):
                    try:
                        user = bot.get_chat(t)
                        target_id = user.id
                    except Exception:
                        bot.reply_to(message, "Не удалось найти пользователя по username. Отправьте числовой ID или ответьте на сообщение пользователя.")
                        return
                else:
                    try:
                        target_id = int(t)
                    except Exception:
                        bot.reply_to(message, "Пожалуйста отправьте числовой ID пользователя или ответьте на сообщение пользователя.")
                        return
            if target_id is None:
                bot.reply_to(message, "Не удалось определить пользователя.")
                del pending[user_id]
                return
            if int(target_id) in [int(x) for x in OWNERS]:
                bot.reply_to(message, "Это создатель — он уже имеет все права.")
                del pending[user_id]
                return
            admins = data.get("admins", [])
            if int(target_id) in [int(x) for x in admins]:
                bot.reply_to(message, f"Пользователь {target_id} уже админ.")
                del pending[user_id]
                return
            admins.append(int(target_id))
            data["admins"] = admins
            save_data(data)
            bot.reply_to(message, f"✅ Пользователь {target_id} добавлен в администратора.")
            del pending[user_id]
            return

        # remove_admin
        if action == "remove_admin":
            target_id = None
            if message.reply_to_message:
                target_id = message.reply_to_message.from_user.id
            else:
                t = text
                if t.startswith("@"):
                    try:
                        user = bot.get_chat(t)
                        target_id = user.id
                    except Exception:
                        bot.reply_to(message, "Не удалось найти пользователя по username. Отправьте числовой ID администратора или ответьте на сообщение администратора.")
                        return
                else:
                    try:
                        target_id = int(t)
                    except Exception:
                        bot.reply_to(message, "Пожалуйста отправьте числовой ID администратора или ответьте на сообщение администратора.")
                        return
            if target_id is None:
                bot.reply_to(message, "Не удалось определить пользователя.")
                del pending[user_id]
                return
            if int(target_id) in [int(x) for x in OWNERS]:
                bot.reply_to(message, "Нельзя удалить создателя!")
                del pending[user_id]
                return
            admins = data.get("admins", [])
            if int(target_id) not in [int(x) for x in admins]:
                bot.reply_to(message, f"Пользователь {target_id} не найден в списке админов.")
                del pending[user_id]
                return
            admins = [int(x) for x in admins if int(x) != int(target_id)]
            data["admins"] = admins
            save_data(data)
            bot.reply_to(message, f"✅ Пользователь {target_id} удалён из администраторов.")
            del pending[user_id]
            return

    # если нет pending — в приватном чате покажем клавиатуру
    if message.chat.type == "private":
        kb = main_keyboard(message.from_user.id)
        bot.send_message(message.chat.id, "Нажми кнопку, чтобы крутить 🎰", reply_markup=kb)

# --- Admin helper command ---
@bot.message_handler(commands=["list_images"])
@admin_only
def list_images_cmd(message):
    if not data["images"]:
        bot.reply_to(message, "Нет изображений")
        return
    text = "Список изображений:\n"
    for img_id, info in data["images"].items():
        text += f"ID {img_id} | L{info.get('level','?')} ⚔{info.get('atk','?')} 🛡{info.get('def','?')}\n"
    bot.reply_to(message, text)

# --- Run ---
if __name__ == '__main__':
    print("Bot started...")
    bot.infinity_polling(timeout=60, long_polling_timeout=60)