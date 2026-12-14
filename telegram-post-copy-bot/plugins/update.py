"""Allow configured owners to update this checkout without shell access."""

import asyncio
import os
import sys
from pathlib import Path

from pyrogram import filters

from config import OWNER_ID
from shared_client import app, client as telethon_client, userbot
from plugins.batch import UB, UC
from plugins.settings import active_conversations
from utils import maintenance
from utils.custom_filters import user_steps
from utils.updater import current_revision, update_checkout


BOT_DIR = Path(__file__).resolve().parent.parent
RUNNING_REVISION = current_revision(BOT_DIR)


async def restart_bot(chat_id):
    # Re-exec the same process and interpreter; no second bot instance is started.
    await asyncio.sleep(0.5)
    try:
        # Commit active sessions before exec closes their file descriptors.
        telethon_client.session.save()
        for bot in (app, userbot, *UB.values(), *UC.values()):
            if getattr(bot, 'is_connected', False):
                await bot.storage.save()
        os.execv(sys.executable, [sys.executable, *sys.argv])
    except Exception:
        maintenance.end_update()
        try:
            await app.send_message(chat_id, 'Restart failed. Please retry /update or restart the bot manually.')
        except Exception:
            pass


@app.on_message(filters.command('update') & filters.private)
async def update_command(_, message):
    if not message.from_user or message.from_user.id not in OWNER_ID:
        return
    if len(message.command) != 1:
        await message.reply_text('Use /update without arguments.')
        return
    if not maintenance.begin_update():
        await message.reply_text('A task or update is running. Wait for it to finish, then send /update again.')
        return
    restarting = False
    try:
        if user_steps or active_conversations:
            await message.reply_text('Finish or cancel the active login/settings conversation before updating.')
            return
        status = await message.reply_text('Checking for updates...')
        try:
            result = await asyncio.to_thread(update_checkout, BOT_DIR, RUNNING_REVISION)
        except Exception:
            await status.edit('Update failed. Check server setup and retry /update.')
            return
        await status.edit(result.message)
        if result.status == 'updated':
            asyncio.create_task(restart_bot(message.chat.id))
            restarting = True
    finally:
        if not restarting:
            maintenance.end_update()
