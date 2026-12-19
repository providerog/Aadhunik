import asyncio
import contextlib
import io
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pyrogram import errors, raw

import app
from mapping import Invalid
from user_session import UserSession


class FakeClient:
    def __init__(self, responses):
        self.is_connected = False
        self.is_initialized = False
        self.no_updates = True
        self.responses = list(responses)
        self.dispatcher = SimpleNamespace(updates_queue=asyncio.Queue())
        self.session = SimpleNamespace(invoke=AsyncMock(side_effect=self.invoke))
        self.storage = SimpleNamespace(user_id=AsyncMock(), is_bot=AsyncMock())

    async def invoke(self, query):
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    async def connect(self):
        self.is_connected = True
        return False

    async def disconnect(self):
        self.is_connected = False

    async def stop(self):
        self.is_connected = self.is_initialized = False

    async def get_me(self):
        return SimpleNamespace(id=123, is_bot=False)

    async def initialize(self):
        self.is_initialized = True

    async def export_session_string(self):
        return "sensitive-session"

    async def check_password(self, password):
        assert password == "test-password"


def authorized(user_id=123, bot=False):
    return raw.types.auth.LoginTokenSuccess(
        authorization=raw.types.auth.Authorization(
            user=raw.types.User(id=user_id, bot=bot)
        )
    )


class QrLoginTests(unittest.IsolatedAsyncioTestCase):
    async def test_qr_confirmation_saves_user_session_and_leaves_no_token_in_output(self):
        token = raw.types.auth.LoginToken(expires=int(time.time()) + 30, token=b"secret-token")
        fake = FakeClient([token, authorized()])
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(output):
            session = UserSession(tmp, 1, "api-hash")
            with patch.object(session, "make_client", return_value=fake):
                await session.begin_qr()
                self.assertFalse(fake.no_updates)
                self.assertIs(await session.qr_exchange(), token)
                image = app.login_qr_image(token.token)
                self.assertEqual(image.read(8), b"\x89PNG\r\n\x1a\n")
                fake.dispatcher.updates_queue.put_nowait((raw.types.UpdateLoginToken(), {}, {}))
                await session.wait_for_qr_update(token.expires)
                self.assertIn("connected", await session.qr_exchange())
                self.assertTrue(fake.no_updates)
                fake.storage.user_id.assert_awaited_once_with(123)
                self.assertNotIn(b"sensitive-session", session.session_file.read_bytes())
                self.assertEqual(session.session_file.stat().st_mode & 0o777, 0o600)
                self.assertIsNone(session.stage)
                await session.close()
        self.assertNotIn("secret-token", output.getvalue())
        self.assertNotIn("sensitive-session", output.getvalue())

    async def test_two_step_password_and_session_persistence(self):
        fake = FakeClient([errors.SessionPasswordNeeded()])
        with tempfile.TemporaryDirectory() as tmp:
            session = UserSession(tmp, 1, "api-hash")
            with patch.object(session, "make_client", return_value=fake):
                await session.begin_qr()
                self.assertIn("Two-step", await session.qr_exchange())
                self.assertEqual(session.stage, "password")
                self.assertIn("connected", await session.reply("test-password"))
                self.assertTrue(session.session_file.is_file())
                await session.close()

    async def test_data_center_migration_uses_telegram_library_session(self):
        migration = raw.types.auth.LoginTokenMigrateTo(dc_id=4, token=b"migration-token")
        fake = FakeClient([migration])
        fake.session.stop = AsyncMock()
        fake.storage.dc_id = AsyncMock(return_value=4)
        fake.storage.auth_key = AsyncMock(return_value=b"library-session-key")
        fake.storage.test_mode = AsyncMock(return_value=False)
        new_session = SimpleNamespace(start=AsyncMock(), invoke=AsyncMock(return_value=authorized()))
        with tempfile.TemporaryDirectory() as tmp:
            session = UserSession(tmp, 1, "api-hash")
            with (
                patch.object(session, "make_client", return_value=fake),
                patch("user_session.Auth", return_value=SimpleNamespace(create=AsyncMock(return_value=b"library-session-key"))),
                patch("user_session.Session", return_value=new_session),
            ):
                await session.begin_qr()
                self.assertIn("connected", await session.qr_exchange())
                self.assertIsInstance(new_session.invoke.await_args.args[0], raw.functions.auth.ImportLoginToken)
                fake.storage.user_id.assert_awaited_once_with(123)
                await session.close()

    async def test_bot_login_is_rejected_without_saving_session(self):
        fake = FakeClient([authorized(bot=True)])
        with tempfile.TemporaryDirectory() as tmp:
            session = UserSession(tmp, 1, "api-hash")
            with patch.object(session, "make_client", return_value=fake):
                await session.begin_qr()
                with self.assertRaisesRegex(Invalid, "user account"):
                    await session.qr_exchange()
                self.assertFalse(session.session_file.exists())
                fake.storage.user_id.assert_not_awaited()
                await session.close()

    async def test_wait_ignores_unrelated_updates_until_token_confirmation(self):
        fake = FakeClient([])
        with tempfile.TemporaryDirectory() as tmp:
            session = UserSession(tmp, 1, "api-hash")
            with patch.object(session, "make_client", return_value=fake):
                await session.begin_qr()
                fake.dispatcher.updates_queue.put_nowait((object(), {}, {}))
                fake.dispatcher.updates_queue.put_nowait((raw.types.UpdateLoginToken(), {}, {}))
                await asyncio.wait_for(session.wait_for_qr_update(time.time() + 3), 1)
                self.assertTrue(fake.dispatcher.updates_queue.empty())
                await session.close()

    async def test_expired_phone_code_closes_session_and_suggests_official_qr(self):
        fake = FakeClient([])
        fake.send_code = AsyncMock(return_value=SimpleNamespace(phone_code_hash="hash"))
        fake.sign_in = AsyncMock(side_effect=errors.PhoneCodeExpired())
        with tempfile.TemporaryDirectory() as tmp:
            session = UserSession(tmp, 1, "api-hash")
            with patch.object(session, "make_client", return_value=fake):
                await session.begin()
                await session.reply("+12345678900")
                with self.assertRaisesRegex(Invalid, "/login qr"):
                    await session.reply("12345")
                self.assertIsNone(session.client)
                self.assertIsNone(session.stage)

class QrDispatcherTests(unittest.IsolatedAsyncioTestCase):
    async def run_login(self, cancel=False, refresh=False):
        import os
        from pyrogram import Client, enums, handlers, types

        class Update:
            def __init__(self, user, text):
                self.user, self.text = user, text

        token = raw.types.auth.LoginToken(expires=int(time.time()) + (-1 if refresh else 30), token=b"qr-secret")
        replacement = raw.types.auth.LoginToken(expires=int(time.time()) + 30, token=b"new-qr-secret")
        user_client = FakeClient([token, replacement, authorized()] if refresh else [token, authorized()])
        done = asyncio.Event()
        photos, deletions, replies = [], [], []
        output = io.StringIO()

        async def start(bot):
            bot.is_connected = True
            bot.skip_updates = True
            bot.me = types.User(id=20, first_name="Bot", is_bot=True, username="ExampleBot")

            async def parse(update, users, chats):
                return types.Message(
                    id=1,
                    chat=types.Chat(id=update.user, type=enums.ChatType.PRIVATE),
                    from_user=types.User(id=update.user, first_name="Synthetic"),
                    text=update.text,
                    outgoing=False,
                ), handlers.MessageHandler

            bot.dispatcher.update_parsers[Update] = parse
            await bot.dispatcher.start()
            bot.dispatcher.updates_queue.put_nowait((Update(2, "/login qr"), {}, {}))
            bot.dispatcher.updates_queue.put_nowait((Update(1, "/login qr"), {}, {}))
            return bot

        async def stop(bot):
            bot.is_connected = False
            await bot.dispatcher.stop()

        async def send_message(bot, chat_id, text, **kwargs):
            replies.append((chat_id, text))
            if "connected" in text or "cancelled" in text:
                if not cancel:
                    done.set()

        async def send_photo(bot, chat_id, photo, **kwargs):
            photos.append((chat_id, photo.read(8)))

            async def delete():
                deletions.append(True)
                if cancel:
                    done.set()
                return True

            if cancel:
                bot.dispatcher.updates_queue.put_nowait((Update(1, "/login cancel"), {}, {}))
            elif not refresh or len(photos) == 2:
                user_client.dispatcher.updates_queue.put_nowait((raw.types.UpdateLoginToken(), {}, {}))
            return SimpleNamespace(delete=delete)

        async def idle():
            await asyncio.wait_for(done.wait(), 5)

        with tempfile.TemporaryDirectory() as directory:
            env = {"API_ID": "123", "API_HASH": "synthetic", "BOT_TOKEN": "synthetic", "OWNER_ID": "1", "DATA_DIR": directory}
            with (
                patch.dict(os.environ, env, clear=True),
                patch.object(UserSession, "make_client", return_value=user_client),
                patch.object(Client, "start", start),
                patch.object(Client, "stop", stop),
                patch.object(Client, "send_message", send_message),
                patch.object(Client, "send_photo", send_photo),
                patch.object(app, "idle", idle),
                contextlib.redirect_stdout(output),
            ):
                await app.main()
        self.assertEqual(photos, [(1, b"\x89PNG\r\n\x1a\n")] * (2 if refresh else 1))
        self.assertEqual(deletions, [True] * (2 if refresh else 1))
        self.assertTrue(all(chat == 1 for chat, _ in replies))
        self.assertNotIn("qr-secret", output.getvalue())
        self.assertNotIn("sensitive-session", output.getvalue())
        return replies, user_client

    async def test_qr_is_sent_only_to_owner_and_removed_after_success(self):
        replies, user_client = await self.run_login()
        self.assertTrue(any("connected" in text for _, text in replies))
        user_client.storage.user_id.assert_awaited_once_with(123)

    async def test_cancel_removes_qr_and_never_activates_session(self):
        replies, user_client = await self.run_login(cancel=True)
        self.assertTrue(any("cancelled" in text for _, text in replies))
        user_client.storage.user_id.assert_not_awaited()
        self.assertFalse(user_client.is_connected)

    async def test_expired_qr_refreshes_before_login(self):
        replies, user_client = await self.run_login(refresh=True)
        self.assertTrue(any("connected" in text for _, text in replies))
        user_client.storage.user_id.assert_awaited_once_with(123)
