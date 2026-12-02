import html
import os
import sqlite3
import threading
from dotenv import load_dotenv
from flask import Flask
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    ChatJoinRequestHandler,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "6054005253"))

REGISTRATION_URL = os.getenv("REGISTRATION_URL", "https://t.me/your_registration_link").strip()
PANEL_URL = os.getenv("PANEL_URL", "https://t.me/your_panel_link").strip()
ADMIN_CONTACT_URL = os.getenv("ADMIN_CONTACT_URL", "https://t.me/myselfvipulkumar").strip()

DB_PATH = "bot_data.db"

# Apne Telegram custom emoji IDs yahan daalo (fallback emojis ke saath)
EMOJI_WAVE = '<tg-emoji emoji-id="5368324170671202286">👋</tg-emoji>'
EMOJI_SPARK = '<tg-emoji emoji-id="5427009714745517609">✨</tg-emoji>'
EMOJI_BYE = '<tg-emoji emoji-id="5359785904535774575">👋</tg-emoji>'

DEFAULTS = {
    "welcome_text": (
        f"{EMOJI_WAVE} <b>Welcome {{name}}!</b> {EMOJI_SPARK}\n\n"
        "Aapki join request receive ho gayi hai.\n"
        "Neeche diye gaye buttons se Registration, Panel aur Admin Contact check karein."
    ),
    "welcome_video": "",
    "farewell_text": (
        f"{EMOJI_BYE} <b>Bye {{name}}!</b>\n\n"
        "Aapne group/channel leave kiya hai. Wapas aana ho toh hamesha swagat hai."
    ),
}


def init_db() -> None:
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS left_users (
                user_id INTEGER PRIMARY KEY,
                first_name TEXT,
                username TEXT,
                chat_id INTEGER,
                left_count INTEGER DEFAULT 1
            )
            """
        )
        for key, val in DEFAULTS.items():
            cur.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, val),
            )
        conn.commit()
    finally:
        conn.close()


def get_setting(key: str) -> str:
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.cursor()
        cur.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cur.fetchone()
        return row[0] if row else DEFAULTS.get(key, "")
    finally:
        conn.close()


def set_setting(key: str, value: str) -> None:
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
        conn.commit()
    finally:
        conn.close()


def record_left_user(user, chat_id: int) -> None:
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO left_users (user_id, first_name, username, chat_id, left_count)
            VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(user_id) DO UPDATE SET
                first_name = excluded.first_name,
                username = excluded.username,
                chat_id = excluded.chat_id,
                left_count = left_users.left_count + 1
            """,
            (user.id, user.first_name or "Member", user.username or "", chat_id),
        )
        conn.commit()
    finally:
        conn.close()


def get_all_left_users() -> list[tuple]:
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.cursor()
        cur.execute("SELECT user_id, first_name, username FROM left_users")
        return cur.fetchall()
    finally:
        conn.close()


def get_left_count() -> int:
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM left_users")
        row = cur.fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


def format_name(name: str | None) -> str:
    return html.escape((name or "Member").strip())


# --- Flask Health Server (Render + UptimeRobot) ---
web_app = Flask(__name__)


@web_app.route("/")
def health():
    return "Bot active", 200


def start_flask() -> None:
    port = int(os.environ.get("PORT", "10000"))
    web_app.run(host="0.0.0.0", port=port, use_reloader=False)


def main_action_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📝 Registration Link", url=REGISTRATION_URL)],
            [InlineKeyboardButton("📊 Panel", url=PANEL_URL)],
            [InlineKeyboardButton("🧑‍💼 Admin Contact", url=ADMIN_CONTACT_URL)],
        ]
    )


def owner_control_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📢 Message All Left Users", callback_data="ask_left_broadcast")],
        ]
    )


# --- Join Request Welcome (Auto DM bina /start ke) ---
async def on_join_request(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    req = update.chat_join_request
    if not req or not req.from_user:
        return

    user = req.from_user
    safe_name = format_name(user.first_name)
    welcome_msg = get_setting("welcome_text").replace("{name}", safe_name)
    video_id = get_setting("welcome_video").strip()
    markup = main_action_buttons()

    try:
        if video_id:
            await context.bot.send_video(
                chat_id=user.id,
                video=video_id,
                caption=welcome_msg,
                parse_mode="HTML",
                reply_markup=markup,
            )
        else:
            await context.bot.send_message(
                chat_id=user.id,
                text=welcome_msg,
                parse_mode="HTML",
                reply_markup=markup,
                disable_web_page_preview=True,
            )
        print(f"Welcome sent to {user.id} ({safe_name})")
    except Exception as exc:
        print(f"Welcome DM failed for {user.id}: {exc}")


# --- Member Leave Handler (Record + Farewell DM) ---
async def on_chat_member_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cm = update.chat_member
    if not cm:
        return

    old_status = cm.old_chat_member.status
    new_status = cm.new_chat_member.status
    user = cm.new_chat_member.user

    if user.is_bot:
        return

    was_in = old_status in ("member", "administrator", "restricted")
    now_left = new_status in ("left", "kicked")

    if was_in and now_left:
        record_left_user(user, cm.chat.id)
        safe_name = format_name(user.first_name)
        farewell_msg = get_setting("farewell_text").replace("{name}", safe_name)
        try:
            await context.bot.send_message(
                chat_id=user.id,
                text=farewell_msg,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        except Exception as exc:
            print(f"Farewell DM failed for {user.id}: {exc}")


async def broadcast_to_left_users(
    context: ContextTypes.DEFAULT_TYPE,
    owner_chat_id: int,
    html_text: str,
) -> None:
    users = get_all_left_users()
    if not users:
        await context.bot.send_message(
            chat_id=owner_chat_id,
            text="Abhi tak koi left user record nahi hua hai.",
        )
        return

    sent = 0
    failed = 0
    for uid, _, _ in users:
        try:
            await context.bot.send_message(
                chat_id=uid,
                text=html_text,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            sent += 1
        except Exception:
            failed += 1

    await context.bot.send_message(
        chat_id=owner_chat_id,
        text=f"Broadcast complete!\nSent: {sent}\nFailed/Blocked: {failed}",
    )


# --- Commands & Callbacks ---
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    safe_name = format_name(update.effective_user.first_name)
    welcome_msg = get_setting("welcome_text").replace("{name}", safe_name)
    video_id = get_setting("welcome_video").strip()
    markup = main_action_buttons()

    if video_id:
        await update.message.reply_video(
            video=video_id,
            caption=welcome_msg,
            parse_mode="HTML",
            reply_markup=markup,
        )
    else:
        await update.message.reply_text(
            welcome_msg,
            parse_mode="HTML",
            reply_markup=markup,
            disable_web_page_preview=True,
        )


async def get_emoji_id_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    reply = update.message.reply_to_message
    if not reply or not reply.entities:
        await update.message.reply_text(
            "Kisi custom emoji wale message ko reply karke /get_emoji_id bhejo."
        )
        return

    found = []
    for ent in reply.entities:
        if ent.type == MessageEntity.CUSTOM_EMOJI and ent.custom_emoji_id:
            ch = reply.text[ent.offset : ent.offset + ent.length] if reply.text else "✨"
            found.append(
                f'<code>&lt;tg-emoji emoji-id="{html.escape(ent.custom_emoji_id)}"&gt;'
                f"{html.escape(ch)}&lt;/tg-emoji&gt;</code>"
            )

    if not found:
        await update.message.reply_text("Is message mein koi custom emoji entity nahi mili.")
        return

    await update.message.reply_text("\n".join(found), parse_mode="HTML")


async def panel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    total_left = get_left_count()
    await update.message.reply_text(
        f"🛠 <b>Admin Control</b>\nRecorded Left Users: <b>{total_left}</b>\n\n"
        "Commands:\n"
        "• <code>/setwelcome text</code>\n"
        "• <code>/setwelcome_video</code> (video ko reply karke)\n"
        "• <code>/clearwelcome_video</code>\n"
        "• <code>/setfarewell text</code>\n"
        "• <code>/left_broadcast text</code>\n"
        "• <code>/get_emoji_id</code> (custom emoji message ko reply karke)",
        parse_mode="HTML",
        reply_markup=owner_control_buttons(),
    )


async def set_welcome_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    parts = update.message.text.split(" ", 1)
    if len(parts) < 2 or not parts[1].strip():
        await update.message.reply_text(
            "Use: <code>/setwelcome Aapka welcome message</code>",
            parse_mode="HTML",
        )
        return

    set_setting("welcome_text", parts[1].strip())
    await update.message.reply_text("Welcome text save ho gaya.")


async def set_welcome_video_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    reply = update.message.reply_to_message
    if not reply or not reply.video:
        await update.message.reply_text(
            "Kisi video message ko reply karke /setwelcome_video bhejo."
        )
        return

    set_setting("welcome_video", reply.video.file_id)
    await update.message.reply_text("Welcome video save ho gayi.")


async def clear_welcome_video_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    set_setting("welcome_video", "")
    await update.message.reply_text("Welcome video hata di gayi.")


async def set_farewell_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user:
        return
    if update.effective_user.id != OWNER_ID:
        return

    parts = update.message.text.split(" ", 1)
    if len(parts) < 2 or not parts[1].strip():
        await update.message.reply_text(
            "Use: <code>/setfarewell Aapka farewell message</code>",
            parse_mode="HTML",
        )
        return

    set_setting("farewell_text", parts[1].strip())
    await update.message.reply_text("Farewell text save ho gaya.")


async def left_broadcast_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_user or not update.effective_chat:
        return
    if update.effective_user.id != OWNER_ID:
        return

    parts = update.message.text.split(" ", 1)
    if len(parts) < 2 or not parts[1].strip():
        await update.message.reply_text(
            "Use: <code>/left_broadcast Sabhi left users ke liye message</code>",
            parse_mode="HTML",
        )
        return

    await broadcast_to_left_users(context, update.effective_chat.id, parts[1].strip())


async def on_button_click(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.message:
        return
    await query.answer()

    if query.from_user.id != OWNER_ID:
        return

    if query.data == "ask_left_broadcast":
        context.user_data["awaiting_left_broadcast"] = True
        await query.message.reply_text(
            "Ab wo message type karke bhejo jo sabhi left users ko send karna hai:"
        )


async def on_private_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text or not update.effective_user or not update.effective_chat:
        return
    if update.effective_user.id != OWNER_ID:
        return

    if context.user_data.get("awaiting_left_broadcast"):
        context.user_data["awaiting_left_broadcast"] = False
        msg_text = update.message.text.strip()
        await broadcast_to_left_users(context, update.effective_chat.id, msg_text)


def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN missing in .env or Render environment variables.")

    init_db()
    threading.Thread(target=start_flask, daemon=True).start()

    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(ChatJoinRequestHandler(on_join_request))
    app.add_handler(ChatMemberHandler(on_chat_member_update, ChatMemberHandler.CHAT_MEMBER))

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("get_emoji_id", get_emoji_id_cmd))
    app.add_handler(CommandHandler("panel", panel_cmd))
    app.add_handler(CommandHandler("setwelcome", set_welcome_cmd))
    app.add_handler(CommandHandler("setwelcome_video", set_welcome_video_cmd))
    app.add_handler(CommandHandler("clearwelcome_video", clear_welcome_video_cmd))
    app.add_handler(CommandHandler("setfarewell", set_farewell_cmd))
    app.add_handler(CommandHandler("left_broadcast", left_broadcast_cmd))

    app.add_handler(CallbackQueryHandler(on_button_click))
    app.add_handler(
        MessageHandler(filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, on_private_text)
    )

    print("Bot is running...")
    app.run_polling(
        allowed_updates=["message", "callback_query", "chat_join_request", "chat_member"]
    )


if __name__ == "__main__":
    main()