"""Shared owner dashboard text and inline keyboards."""

from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup


WELCOME = (
    "<b>✦ 𝐏𝐨𝐬𝐭 𝐂𝐨𝐩𝐲 𝐁𝐨𝐭 ✦</b>\n\n"
    "<blockquote>Apne posts ko aasani se copy aur manage karein.\n"
    "Neeche se koi option chunein.</blockquote>\n\n"
    "📥 <b>Single</b> · ek post\n"
    "📚 <b>Batch</b> · do links ke beech\n"
    "🗂 <b>Queue</b> · ek saath kai posts"
)

HELP = (
    "<b>✦ 𝐂𝐨𝐦𝐦𝐚𝐧𝐝 𝐆𝐮𝐢𝐝𝐞 ✦</b>\n\n"
    "<blockquote>Post copy karne ke liye neeche diye commands use karein.</blockquote>\n\n"
    "📥 /single — ek post copy karein\n"
    "📚 /batch — pehla aur aakhri post link bhejein\n"
    "🗂 /queue — posts add karein; sabhi Added confirmations ke baad /queue done bhejein\n"
    "📊 /queue status — progress; /queue retry ya /queue skip — paused post\n\n"
    "🤖 /filebot add @username -100DB_CHANNEL_ID — file bot add karein\n"
    "🔐 /login — source account; /setbot — sending bot; /settings — post destination\n"
    "🚪 /logout — account logout; /rembot — sending bot remove; /status — account status\n"
    "🔄 /update — bot update; /set — command menu refresh\n"
    "⏹ /stop ya /cancel — current kaam rokein; /help — yeh guide"
)

SETUP = (
    "<b>✦ 𝐐𝐮𝐢𝐜𝐤 𝐒𝐞𝐭𝐮𝐩 ✦</b>\n\n"
    "<blockquote>Media DB aur final post destination alag settings hain.</blockquote>\n\n"
    "1. /login se source account login karein.\n"
    "2. /setbot se sending bot set karein.\n"
    "3. /filebot add @username -100DB_CHANNEL_ID se media DB set karein.\n"
    "4. /filebot use @username se file bot chunein.\n"
    "5. /settings → Set Chat ID mein final post destination set karein."
)


class CommandMessage:
    """Present a callback as a command while retaining the original reply methods."""

    def __init__(self, query, command):
        self._message = query.message
        self.from_user = query.from_user
        self.command = command

    def __getattr__(self, name):
        return getattr(self._message, name)


def dashboard_buttons():
    return [
        [InlineKeyboardButton("📥 Single", callback_data="dash:single"),
         InlineKeyboardButton("📚 Batch", callback_data="dash:batch")],
        [InlineKeyboardButton("🗂 Queue", callback_data="dash:queue"),
         InlineKeyboardButton("🤖 File Bots", callback_data="dash:filebots")],
        [InlineKeyboardButton("⚙️ Setup", callback_data="dash:setup"),
         InlineKeyboardButton("📖 Help", callback_data="dash:help")],
    ]


def dashboard_keyboard():
    return InlineKeyboardMarkup(dashboard_buttons())


def queue_keyboard(paused=False):
    if paused:
        return InlineKeyboardMarkup([[
            InlineKeyboardButton("🔄 Retry", callback_data="qctl:retry"),
            InlineKeyboardButton("⏭ Skip", callback_data="qctl:skip"),
        ]])
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("▶️ Start", callback_data="qctl:done"),
        InlineKeyboardButton("📊 Status", callback_data="qctl:status"),
    ]])
