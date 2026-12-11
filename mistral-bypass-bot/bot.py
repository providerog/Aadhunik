"""Standalone Telegram bot for resolving supported shortener links."""

import asyncio
import logging
import os

from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.handlers import MessageHandler

from shortener import ResolutionError, resolve


logger = logging.getLogger(__name__)
resolve_slots = asyncio.Semaphore(2)


async def start_command(client, message):
    await message.reply_text(
        "Send a link directly, or use /bypass LINK. "
        "The next link may have another verification step."
    )


async def bypass_command(client, message):
    if len(message.command) != 2:
        return await message.reply_text(
            "Usage: /bypass https://example.com/short-link"
        )
    await resolve_message(message, message.command[1])


async def link_message(client, message):
    await resolve_message(message, message.text.strip())


async def resolve_message(message, url):
    if resolve_slots.locked():
        return await message.reply_text("The resolver is busy. Please try again shortly.")

    async with resolve_slots:
        status = await message.reply_text("Resolving the link...")
        try:
            loop = asyncio.get_running_loop()
            destination = await loop.run_in_executor(None, resolve, url)
            if len(destination) > 3500:
                raise ResolutionError("The destination link is too long to send")
        except ResolutionError as exc:
            return await status.edit_text(
                f"Could not resolve the link: {exc}", parse_mode=ParseMode.DISABLED
            )
        except Exception:
            logger.exception("Link resolution failed")
            return await status.edit_text("Could not resolve the link. Please try again later.")

    await status.edit_text(
        f"Next link (it may have another verification step):\n{destination}",
        parse_mode=ParseMode.DISABLED,
        disable_web_page_preview=True,
    )


def make_client():
    api_id = os.environ.get("API_ID", "")
    api_hash = os.environ.get("API_HASH", "")
    bot_token = os.environ.get("BOT_TOKEN", "")
    if not api_id.isdigit() or not api_hash or not bot_token:
        raise ValueError("Set API_ID, API_HASH and BOT_TOKEN environment variables")
    client = Client(
        "mistral_bypass_bot", api_id=int(api_id), api_hash=api_hash,
        bot_token=bot_token, in_memory=True,
    )
    client.add_handler(MessageHandler(start_command, filters.command("start") & filters.private))
    client.add_handler(MessageHandler(bypass_command, filters.command("bypass") & filters.private))
    client.add_handler(MessageHandler(link_message, filters.regex(r"^https?://\S+$") & filters.private))
    return client


def main():
    logging.basicConfig(level=logging.INFO)
    try:
        client = make_client()
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    client.run()


if __name__ == "__main__":
    main()
