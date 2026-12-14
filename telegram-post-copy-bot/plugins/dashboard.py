"""Owner-only shortcuts for the Telegram dashboard."""

from pyrogram import enums, filters

from config import OWNER_ID
from shared_client import app
from utils.bot_ui import CommandMessage, HELP, SETUP, dashboard_keyboard


@app.on_callback_query(filters.regex(r"^dash:(single|batch|queue|filebots|setup|help)$"))
async def dashboard_callback(client, query):
    owner = getattr(getattr(query, "from_user", None), "id", None)
    message = getattr(query, "message", None)
    if owner not in OWNER_ID or getattr(getattr(message, "chat", None), "id", None) != owner:
        await query.answer("This menu is only available to the owner.", show_alert=True)
        return
    action = query.data.split(":", 1)[1]
    await query.answer()
    if action in ("help", "setup"):
        await message.reply_text(HELP if action == "help" else SETUP,
                                 parse_mode=enums.ParseMode.HTML,
                                 reply_markup=dashboard_keyboard())
        return

    command = ["filebot", "list"] if action == "filebots" else [action]
    request = CommandMessage(query, command)
    if action in ("single", "batch"):
        from plugins.batch import process_cmd
        await process_cmd(client, request)
    elif action == "queue":
        from plugins.queue import queue_command
        await queue_command(client, request)
    else:
        from plugins.filebot import filebot_command
        await filebot_command(client, request)
