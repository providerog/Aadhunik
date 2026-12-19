"""Exercise the real dispatcher without contacting Telegram."""

import asyncio
import contextlib
import io
import logging
import os
import tempfile
import unittest
from unittest.mock import patch

from pyrogram import Client, enums, handlers, types

import app


class SyntheticUpdate:
    def __init__(self, user_id):
        self.user_id = user_id


class DispatcherSmoke(unittest.IsolatedAsyncioTestCase):
    async def run_bot(self, fail_reply=False):
        replies = []
        event = asyncio.Event()
        output = io.StringIO()

        async def fake_start(client):
            client.is_connected = True
            client.skip_updates = True
            client.me = types.User(
                id=20, first_name="Bot", is_bot=True, username="ExampleBot"
            )

            async def parse(update, users, chats):
                message = types.Message(
                    id=1,
                    chat=types.Chat(id=update.user_id, type=enums.ChatType.PRIVATE),
                    from_user=types.User(id=update.user_id, first_name="Synthetic"),
                    text="/start",
                    outgoing=False,
                )
                return message, handlers.MessageHandler

            client.dispatcher.update_parsers[SyntheticUpdate] = parse
            await client.dispatcher.start()
            await asyncio.sleep(0)
            client.dispatcher.updates_queue.put_nowait((SyntheticUpdate(2), {}, {}))
            client.dispatcher.updates_queue.put_nowait((SyntheticUpdate(1), {}, {}))
            return client

        async def fake_stop(client):
            client.is_connected = False
            await client.dispatcher.stop()

        async def fake_send(client, chat_id, text, **kwargs):
            await kwargs["reply_markup"].write(client)
            replies.append((chat_id, text))
            event.set()
            if fail_reply:
                raise RuntimeError("synthetic-secret-must-not-appear")

        async def fake_idle():
            await asyncio.wait_for(event.wait(), timeout=5)

        disabled = logging.root.manager.disable
        try:
            logging.disable(logging.CRITICAL)
            with tempfile.TemporaryDirectory() as directory:
                env = {
                    "API_ID": "123",
                    "API_HASH": "synthetic",
                    "BOT_TOKEN": "synthetic",
                    "OWNER_ID": "1",
                    "DATA_DIR": directory,
                }
                with (
                    patch.dict(os.environ, env, clear=True),
                    patch.object(Client, "start", fake_start),
                    patch.object(Client, "stop", fake_stop),
                    patch.object(Client, "send_message", fake_send),
                    patch.object(app, "idle", fake_idle),
                    contextlib.redirect_stdout(output),
                ):
                    await app.main()
        finally:
            logging.disable(disabled)
        return replies, output.getvalue()

    async def test_owner_receives_start_and_other_user_is_ignored(self):
        replies, output = await self.run_bot()
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0][0], 1)
        self.assertIn("/settings", replies[0][1])
        self.assertIn("Telegram connected: @ExampleBot", output)

    async def test_reply_error_is_reported_without_secret(self):
        _, output = await self.run_bot(fail_reply=True)
        self.assertIn("Reply failed: RuntimeError", output)
        self.assertNotIn("synthetic-secret-must-not-appear", output)
