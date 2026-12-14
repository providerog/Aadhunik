"""Owner-managed list of file-sharing bot usernames."""

import re

from pyrogram import enums, filters

from config import OWNER_ID
from shared_client import app
from utils.func import get_user_data_key, save_user_data
from utils.file_selection import selection_callback
from utils import maintenance


SETTING = "file_sharing_bots"
USERNAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{1,28}bot\Z", re.IGNORECASE)
USAGE = (
    "Use /filebot add @username -100DB_CHANNEL_ID, /filebot use @username, "
    "/filebot remove @username, /filebot list, or /filebot off. "
    "Set the separate post destination in /settings → Set Chat ID."
)


def parse_username(value):
    username = value.removeprefix("@")
    if not USERNAME.fullmatch(username):
        raise ValueError("Provide a Telegram bot username, such as @example_bot.")
    return username.lower()


@app.on_message(filters.command("filebot") & filters.private)
async def filebot_command(_, message):
    if not message.from_user or message.from_user.id not in OWNER_ID:
        return
    user_id = message.from_user.id
    args = message.command[1:]
    if not args:
        await message.reply_text(USAGE)
        return
    action = args[0].lower()
    expected = 1 if action in ("list", "off") else 3 if action == "add" else 2
    if action not in ("add", "use", "remove", "list", "off") or len(args) != expected:
        await message.reply_text(USAGE)
        return
    # Serialize settings changes with copies and other changes in this process.
    # Checking is_working() alone leaves a race across the database awaits below.
    work_key = ("copy", user_id)
    if action != "list" and not maintenance.begin_work(work_key):
        await message.reply_text("Finish or /stop the current copy before changing the file-sharing bot.")
        return
    try:
        await _apply_command(message, user_id, args, action)
    finally:
        if action != "list":
            maintenance.end_work(work_key)


async def _apply_command(message, user_id, args, action):
    username = None
    if len(args) > 1:
        try:
            username = parse_username(args[1])
        except ValueError as exc:
            await message.reply_text(str(exc))
            return
    channel_id = None
    if action == "add":
        if not re.fullmatch(r"-100[0-9]+", args[2]) or int(args[2]) >= -100:
            await message.reply_text("Use a numeric DB channel ID starting with -100.")
            return
        channel_id = int(args[2])

    saved = await get_user_data_key(user_id, SETTING, None) or {}
    bots = saved.get("bots", {})
    # The earlier unshipped prototype saved a list without DB channel IDs.
    if isinstance(bots, list):
        bots = {name: None for name in bots}
    if not isinstance(bots, dict):
        await message.reply_text("File bot settings are invalid. Please reset them before retrying.")
        return
    active = saved.get("active")
    if action == "list":
        if not bots:
            await message.reply_text("No file-sharing bots saved. " + USAGE)
            return
        lines = [f"@{bot}: {channel or 'DB channel missing'}" + (" (selected)" if bot == active else "")
                 for bot, channel in bots.items()]
        destination = await get_user_data_key(user_id, "chat_id", None)
        await message.reply_text(
            "Saved file-sharing bots (media DB):\n" + "\n".join(lines) +
            f"\nPost destination: {destination or 'current chat (set in /settings)'}",
            parse_mode=enums.ParseMode.DISABLED,
        )
        return
    if action == "add":
        bots = {**bots, username: channel_id}
        active = active or username
    elif action == "use":
        if username not in bots or not bots[username]:
            await message.reply_text("That bot is not saved. Add it first with /filebot add @username.")
            return
        active = username
    elif action == "remove":
        if username not in bots:
            await message.reply_text("That bot is not saved.")
            return
        bots = {bot: channel for bot, channel in bots.items() if bot != username}
        if active == username:
            active = None
    elif action == "off":
        active = None
    await save_user_data(user_id, SETTING, {"bots": bots, "active": active})
    selected = f"@{active}" if active else "none"
    await message.reply_text(f"File-sharing bot settings saved. Selected: {selected}.", parse_mode=enums.ParseMode.DISABLED)


@app.on_callback_query(filters.regex(r"^fs:"))
async def filebot_selection_callback(_, query):
    if not query.from_user or query.from_user.id not in OWNER_ID:
        return
    await selection_callback(query)
