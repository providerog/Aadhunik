"""Standalone Telegram bot for resolving supported shortener links."""

import asyncio
import http.client
import json
import logging
import os
import re

from shortener import ResolutionError, resolve


logger = logging.getLogger(__name__)
resolve_slots = asyncio.Semaphore(2)
MAX_LINKS_PER_MESSAGE = 5


async def start_command(client, message):
    await message.reply_text(
        "Send up to five links, or use /bypass LINK. "
        "The next link may have another verification step."
    )


async def bypass_command(client, message):
    if len(message.command) != 2:
        return await message.reply_text(
            "Usage: /bypass https://example.com/short-link"
        )
    await resolve_message(message, message.command[1])


async def link_message(client, message):
    links = message.text.split()
    if len(links) > MAX_LINKS_PER_MESSAGE:
        return await message.reply_text(f"Send at most {MAX_LINKS_PER_MESSAGE} links at a time.")
    for index, url in enumerate(links, 1):
        label = f"Link {index}/{len(links)}: " if len(links) > 1 else ""
        await resolve_message(message, url, label)


async def resolve_message(message, url, label=""):
    if resolve_slots.locked():
        return await message.reply_text(f"{label}The resolver is busy. Please try again shortly.")

    async with resolve_slots:
        status = await message.reply_text(f"{label}Resolving the link...")
        try:
            loop = asyncio.get_running_loop()
            destination = await loop.run_in_executor(None, resolve, url)
            if len(destination) > 3500:
                raise ResolutionError("The destination link is too long to send")
        except ResolutionError as exc:
            return await status.edit_text(
                f"{label}Could not resolve the link: {exc}"
            )
        except Exception:
            logger.exception("Link resolution failed")
            return await status.edit_text(f"{label}Could not resolve the link. Please try again later.")

    await status.edit_text(
        f"{label}Next link (it may have another verification step):\n{destination}",
        link_preview_options={"is_disabled": True},
    )


class TelegramError(Exception):
    def __init__(self, code):
        self.code = code
        if code in (401, 404):
            super().__init__("Telegram rejected BOT_TOKEN. Use the token from BotFather.")
        elif code == 409:
            super().__init__("Telegram polling conflict. Stop the other bot process or remove the active webhook.")
        else:
            super().__init__(f"Telegram Bot API request failed (HTTP {code}).")


class TelegramBot:
    def __init__(self, token):
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            raise ValueError("Set BOT_TOKEN to the token from BotFather.")
        self.token = token

    async def request(self, method, **params):
        return await asyncio.to_thread(self._request, method, params)

    def _request(self, method, params):
        connection = http.client.HTTPSConnection("api.telegram.org", timeout=40)
        try:
            connection.request(
                "POST", f"/bot{self.token}/{method}", json.dumps(params),
                {"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            if response.status != 200:
                raise TelegramError(response.status)
            data = json.load(response)
            if not data.get("ok"):
                raise TelegramError(data.get("error_code", 500))
            return data["result"]
        finally:
            connection.close()

    async def dispatch(self, update, username):
        message = update.get("message", {})
        if message.get("chat", {}).get("type") != "private":
            return
        incoming = IncomingMessage(self, message)
        parts = incoming.text.split()
        if not parts:
            return
        command, _, recipient = parts[0].lower().partition("@")
        if command in ("/start", "/bypass") and (not recipient or recipient == username.lower()):
            incoming.command = parts
            handler = start_command if command == "/start" else bypass_command
            await handler(self, incoming)
        elif message.get("text") and all(re.fullmatch(r"https?://\S+", part, re.I) for part in parts):
            await link_message(self, incoming)

    async def run(self):
        me = await self.request("getMe")
        logger.info("Bot started as @%s", me["username"])
        offset = 0
        while True:
            try:
                updates = await self.request(
                    "getUpdates", offset=offset, timeout=25, limit=2,
                    allowed_updates=["message"],
                )
            except TelegramError as exc:
                if exc.code in (401, 404, 409):
                    raise
                logger.warning("%s Retrying in 5 seconds.", exc)
                await asyncio.sleep(5)
                continue
            except (OSError, http.client.HTTPException):
                logger.warning("Telegram connection failed. Retrying in 5 seconds.")
                await asyncio.sleep(5)
                continue
            for update, result in zip(updates, await asyncio.gather(
                *(self.dispatch(update, me["username"]) for update in updates),
                return_exceptions=True,
            )):
                if isinstance(result, TelegramError) and result.code in (401, 404, 409):
                    raise result
                if isinstance(result, Exception):
                    logger.warning("Could not handle Telegram update (%s).", type(result).__name__)
                offset = update["update_id"] + 1


class IncomingMessage:
    def __init__(self, bot, message):
        self.bot = bot
        self.chat_id = message["chat"]["id"]
        self.text = message.get("text") or message.get("caption") or ""

    async def reply_text(self, text):
        sent = await self.bot.request("sendMessage", chat_id=self.chat_id, text=text)
        return SentMessage(self.bot, self.chat_id, sent["message_id"])


class SentMessage:
    def __init__(self, bot, chat_id, message_id):
        self.bot = bot
        self.chat_id = chat_id
        self.message_id = message_id

    async def edit_text(self, text, **options):
        return await self.bot.request(
            "editMessageText", chat_id=self.chat_id, message_id=self.message_id,
            text=text, **options,
        )


def make_client():
    return TelegramBot(os.environ.get("BOT_TOKEN", "").strip())


def main():
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(make_client().run())
    except (ValueError, TelegramError) as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, http.client.HTTPException):
        raise SystemExit("Could not connect to Telegram. Check access to api.telegram.org.") from None
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
