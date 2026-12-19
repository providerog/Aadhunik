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
    def __init__(self, user_id, text="/start"):
        self.user_id = user_id
        self.text = text


class DispatcherSmoke(unittest.IsolatedAsyncioTestCase):
    async def run_bot(self, fail_reply=False, source_session=None):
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
                    text="/source add -1003664590902" if source_session else "/start",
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
                    patch.object(app, "UserSession", return_value=source_session)
                    if source_session
                    else contextlib.nullcontext(),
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

    async def test_source_add_uses_logged_in_member_account(self):
        from test_user_source import Reader

        class Session:
            def __init__(self):
                self.client = Reader()
                self.stage = None

            async def restore(self):
                return True

            async def close(self):
                pass

        for protected in (False, True):
            session = Session()
            session.client.protected = protected
            replies, _ = await self.run_bot(source_session=session)
            self.assertEqual(len(replies), 1)
            self.assertIn("Sources: -1003664590902", replies[0][1])

    async def run_login_sequence(self, delete_ok=True):
        event = asyncio.Event()
        output = io.StringIO()
        replies, deleted, processed = [], [], []

        class Session:
            stage = None
            client = None

            async def restore(self):
                return False

            async def close(self):
                self.stage = None

            async def begin(self):
                self.stage = "phone"
                return "Send phone"

            async def reply(self, text):
                self.assert_deleted(text)
                processed.append(text)
                self.stage = None
                return "Done"

            def assert_deleted(self, text):
                if text not in deleted:
                    raise AssertionError("credential processed before deletion")

        async def start(client):
            client.is_connected = True
            client.skip_updates = True
            client.me = types.User(
                id=20, first_name="Bot", is_bot=True, username="ExampleBot"
            )

            async def parse(update, users, chats):
                return types.Message(
                    id=1,
                    chat=types.Chat(id=update.user_id, type=enums.ChatType.PRIVATE),
                    from_user=types.User(id=update.user_id, first_name="Synthetic"),
                    text=update.text,
                    outgoing=False,
                ), handlers.MessageHandler

            client.dispatcher.update_parsers[SyntheticUpdate] = parse
            await client.dispatcher.start()
            await asyncio.sleep(0)
            for update in (
                SyntheticUpdate(2, "/login"),
                SyntheticUpdate(1, "/login"),
                SyntheticUpdate(2, "other-secret"),
                SyntheticUpdate(1, "/owner-secret"),
            ):
                client.dispatcher.updates_queue.put_nowait((update, {}, {}))
            return client

        async def stop(client):
            client.is_connected = False
            await client.dispatcher.stop()

        async def send(client, chat_id, text, **kwargs):
            replies.append((chat_id, text))
            if len(replies) == 2:
                event.set()

        async def delete(message):
            if delete_ok:
                deleted.append(message.text)
            return delete_ok

        async def idle():
            await asyncio.wait_for(event.wait(), timeout=5)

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
                patch.object(app, "UserSession", return_value=Session()),
                patch.object(Client, "start", start),
                patch.object(Client, "stop", stop),
                patch.object(Client, "send_message", send),
                patch.object(types.Message, "delete", delete),
                patch.object(app, "idle", idle),
                contextlib.redirect_stdout(output),
            ):
                await app.main()
        return replies, deleted, processed, output.getvalue()

    async def test_login_secrets_deleted_before_processing(self):
        replies, deleted, processed, output = await self.run_login_sequence()
        self.assertEqual(replies, [(1, "Send phone"), (1, "Done")])
        self.assertEqual(deleted, ["/owner-secret"])
        self.assertEqual(processed, ["/owner-secret"])
        self.assertNotIn("owner-secret", output)

    async def test_login_aborts_if_secret_message_was_not_deleted(self):
        replies, deleted, processed, output = await self.run_login_sequence(False)
        self.assertIn("login cancelled", replies[-1][1])
        self.assertEqual(deleted, [])
        self.assertEqual(processed, [])
        self.assertNotIn("owner-secret", output)
