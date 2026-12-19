import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch

from pyrogram import enums, errors, types

from mapping import Invalid
from media_transfer import clear_interrupted_downloads, temp_prefix
from queue_store import Store
from user_session import UserSession
from worker import Worker

SRC, DEST, DB = -1003664590902, -1001234567891, -1001234567892
URL = "https://t.me/c/3664590902/1"


def message(chat, mid, file_id, unique_id, caption="original", *, protected=False):
    return types.Message(
        id=mid,
        chat=types.Chat(id=chat, type=enums.ChatType.CHANNEL),
        document=Obj(
            file_id=file_id, file_unique_id=unique_id, file_name="example.bin"
        ),
        caption=caption,
        has_protected_content=protected,
    )


class Reader:
    is_connected = True
    is_initialized = True

    def __init__(self):
        self.can_access = True
        self.protected = False
        self.wrong_id = False
        self.media_protected = False
        self.need_refresh = False
        self.album = False
        self.changed = False
        self.member_status = enums.ChatMemberStatus.MEMBER
        self.original = b"authorised source content"

    async def get_chat(self, channel):
        if not self.can_access or self.need_refresh:
            raise errors.ChannelInvalid()
        return Obj(
            id=channel + int(self.wrong_id),
            type=enums.ChatType.CHANNEL,
            has_protected_content=self.protected,
        )

    async def get_dialogs(self):
        if self.can_access:
            self.need_refresh = False
            yield Obj(chat=Obj(id=SRC))

    async def get_chat_member(self, channel, who):
        return Obj(status=self.member_status)

    async def get_chat_history(self, channel, limit):
        yield self.source()

    def source(self, mid=1):
        result = message(
            SRC,
            mid,
            f"user-file-{mid}",
            f"source-unique-{mid}" + ("-changed" if self.changed else ""),
            protected=self.media_protected,
        )
        result.chat.has_protected_content = self.protected
        if self.album:
            result.media_group_id = "synthetic-album"
        return result

    async def get_messages(self, channel, mid, replies=0):
        assert channel == SRC and mid in (1, 2)
        return self.source(mid)

    async def get_media_group(self, channel, mid):
        assert channel == SRC
        return [self.source(2), self.source(1)]

    async def download_media(self, item, file_name):
        Path(file_name).write_bytes(self.original + str(item.id).encode())
        return file_name


class Bot:
    def __init__(self):
        self.messages = {}
        self.payloads = {}
        self.uploads = 0
        self.destinations = []
        self.tamper = False
        self.refuse_db = False
        self.protected_db = False

    async def get_chat(self, channel):
        assert channel in (DB, DEST), "bot must not access source"
        return Obj(
            id=channel,
            type=enums.ChatType.CHANNEL,
            has_protected_content=self.protected_db and channel == DB,
        )

    async def get_chat_member(self, channel, who):
        assert channel in (DB, DEST), "bot must not access source"
        if self.refuse_db and channel == DB:
            raise errors.Forbidden()
        return Obj(
            status=enums.ChatMemberStatus.ADMINISTRATOR,
            privileges=Obj(can_post_messages=True),
            user=Obj(is_bot=True, id=111, username="examplebot"),
        )

    async def send_cached_media(self, chat, file_id, caption, **kwargs):
        if file_id.startswith("user-file-"):
            raise errors.FileReferenceExpired()
        if chat == DEST:
            self.destinations.append(file_id)
        return message(
            chat, 300 + len(self.destinations), file_id, "uploaded-unique", caption
        )

    async def send_document(self, chat, path, caption, **kwargs):
        self.uploads += 1
        self.payloads[101] = Path(path).read_bytes()
        self.messages[101] = message(chat, 101, "bot-file", "uploaded-unique", caption)
        return self.messages[101]

    async def send_media_group(self, chat, parts):
        if parts[0].media.startswith("user-file-"):
            raise errors.FileReferenceExpired()
        if Path(parts[0].media).is_file():
            self.uploads += 1
            for i, part in enumerate(parts):
                mid = 101 + i
                self.payloads[mid] = Path(part.media).read_bytes()
                self.messages[mid] = message(
                    chat, mid, f"bot-file-{i}", f"uploaded-unique-{i}", part.caption
                )
            return [self.messages[101 + i] for i in range(len(parts))]
        if chat == DEST:
            self.destinations.extend(part.media for part in parts)
        return [
            message(chat, 300 + i, part.media, f"uploaded-unique-{i}", part.caption)
            for i, part in enumerate(parts)
        ]

    async def get_messages(self, channel, ids, replies=0):
        assert channel == DB
        return [self.messages[i] for i in ids]

    async def download_media(self, item, file_name):
        Path(file_name).write_bytes(
            b"wrong file" if self.tamper else self.payloads[item.id]
        )
        return file_name


class UserSourceFlow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(str(Path(tmp.name) / "queue.sqlite"))
        self.addCleanup(self.store.sql.close)
        self.store.set("bots", {"examplebot": [111, DB]})
        self.store.set("selected", "examplebot")
        self.cfg = Obj(
            sources={SRC},
            dest=DEST,
            bindings={"examplebot": [111, DB]},
            position="after",
            owner=1,
        )
        self.reader, self.bot = Reader(), Bot()
        self.worker = Worker(self.bot, self.store, self.cfg, Obj(client=self.reader))

    async def test_non_admin_reader_and_verified_cross_session_upload(self):
        self.reader.need_refresh = True
        await self.worker.check_source(SRC)
        self.store.enqueue([URL], self.cfg)
        self.assertIn("Link generated", await self.worker.tick())
        self.assertEqual(self.bot.uploads, 1)
        job = self.store.job(1)
        self.assertEqual(job["uploads"], [101])
        self.assertEqual(job["uploaded_identity"], [["document", "uploaded-unique"]])
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("Published", await self.worker.tick())
        self.assertEqual(self.bot.destinations, ["bot-file"])

    async def test_mismatch_blocks_wrong_file(self):
        self.store.enqueue([URL], self.cfg)
        await self.worker.tick()
        self.bot.tamper = True
        job = self.store.job(1)
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("differs from source", await self.worker.tick())
        self.assertEqual(self.bot.destinations, [])
        self.assertEqual(self.bot.uploads, 1)

    async def uncertain_upload(self):
        async def posted_then_failed(chat, path, caption, **kwargs):
            stored = await send_document(chat, path, caption, **kwargs)
            stored.date = datetime.now(timezone.utc)
            raise TypeError("private exception text")

        send_document = self.bot.send_document
        self.store.enqueue([URL], self.cfg)
        with patch.object(self.bot, "send_document", posted_then_failed):
            summary = await self.worker.tick()
        self.assertIn("Uncertain", summary)
        self.assertIn("posted_then_failed", summary)
        self.assertNotIn("private exception text", summary)
        self.assertEqual(self.bot.destinations, [])
        return self.store.job(1)

    async def test_recover_verified_upload_after_send_response_error(self):
        job = await self.uncertain_upload()
        await self.worker.recover_upload(job, [101])
        self.assertIn("Link generated", await self.worker.tick())
        self.assertEqual(self.bot.destinations, [])
        job = self.store.job(1)
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("Published", await self.worker.tick())
        self.assertEqual(self.bot.uploads, 1)
        self.assertEqual(self.bot.destinations, ["bot-file"])

    async def test_recovery_rejects_old_or_wrong_db_file(self):
        job = await self.uncertain_upload()
        stored = self.bot.messages[101]
        date = stored.date
        stored.date -= timedelta(days=1)
        with self.assertRaisesRegex(Invalid, "outside this job"):
            await self.worker.recover_upload(job, [101])
        stored.date = date
        self.bot.tamper = True
        with self.assertRaisesRegex(Invalid, "differs from source"):
            await self.worker.recover_upload(job, [101])
        job = self.store.job(1)
        self.assertEqual(job["status"], "Uncertain")
        self.assertEqual(job["uploads"], [])
        self.assertIsNone(job["link"])

    async def test_source_change_after_preview_blocks_publication(self):
        self.store.enqueue([URL], self.cfg)
        await self.worker.tick()
        self.reader.changed = True
        job = self.store.job(1)
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("source changed", await self.worker.tick())
        self.assertEqual(self.bot.destinations, [])

    async def test_changed_transfer_receipt_blocks_publication(self):
        self.store.enqueue([URL], self.cfg)
        await self.worker.tick()
        job = self.store.job(1)
        job["transfer_hashes"] = ["0" * 64]
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("receipt mismatch", await self.worker.tick())
        self.assertEqual(self.bot.destinations, [])

    async def test_retry_after_link_failure_does_not_reupload(self):
        self.store.enqueue([URL], self.cfg)
        with patch("worker.link_for", side_effect=Invalid("link failure")):
            self.assertIn("Failed", await self.worker.tick())
        job = self.store.job(1)
        self.assertEqual(job["uploads"], [101])
        self.store.save(job, "Queued")
        self.assertIn("Link generated", await self.worker.tick())
        self.assertEqual(self.bot.uploads, 1)

    async def test_album_preserves_order_and_verifies_each_member(self):
        self.reader.album = True
        self.store.enqueue([URL], self.cfg)
        self.assertIn("Link generated", await self.worker.tick())
        job = self.store.job(1)
        self.assertEqual(job["members"], [1, 2])
        self.assertEqual(job["uploads"], [101, 102])
        self.assertEqual(self.bot.payloads[101], self.reader.original + b"1")
        self.assertEqual(self.bot.payloads[102], self.reader.original + b"2")
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("Published", await self.worker.tick())
        self.assertEqual(self.bot.destinations, ["bot-file-0", "bot-file-1"])

    async def test_access_and_channel_identity_fail_closed(self):
        self.reader.can_access = False
        with self.assertRaisesRegex(Invalid, "cannot access"):
            await self.worker.check_source(SRC)
        self.reader.can_access = True
        self.reader.wrong_id = True
        with self.assertRaisesRegex(Invalid, "does not match"):
            await self.worker.check_source(SRC)

    async def test_protected_source_and_post_use_verified_user_transfer(self):
        self.reader.protected = True
        self.reader.media_protected = True
        await self.worker.check_source(SRC)
        self.store.enqueue([URL], self.cfg)
        self.assertIn("Link generated", await self.worker.tick())
        job = self.store.job(1)
        self.assertEqual(job["uploads"], [101])
        self.assertEqual(self.bot.uploads, 1)
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("Published", await self.worker.tick())
        self.assertEqual(self.bot.destinations, ["bot-file"])

    async def test_protected_post_in_unprotected_channel(self):
        self.reader.media_protected = True
        self.store.enqueue([URL], self.cfg)
        self.assertIn("Link generated", await self.worker.tick())
        self.assertEqual(self.bot.uploads, 1)

    async def test_protected_album_preserves_order(self):
        self.reader.protected = True
        self.reader.media_protected = True
        self.reader.album = True
        self.store.enqueue([URL], self.cfg)
        self.assertIn("Link generated", await self.worker.tick())
        job = self.store.job(1)
        self.assertEqual(job["members"], [1, 2])
        self.assertEqual(job["uploads"], [101, 102])
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("Published", await self.worker.tick())
        self.assertEqual(self.bot.destinations, ["bot-file-0", "bot-file-1"])

    async def test_protected_media_mismatch_blocks_publication(self):
        self.reader.protected = True
        self.reader.media_protected = True
        self.store.enqueue([URL], self.cfg)
        await self.worker.tick()
        self.bot.tamper = True
        job = self.store.job(1)
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("differs from source", await self.worker.tick())
        self.assertEqual(self.bot.destinations, [])

    async def test_protected_cached_reference_uses_same_media_identity(self):
        class CachedBot(Bot):
            async def send_cached_media(self, chat, file_id, caption, **kwargs):
                if file_id.startswith("user-file-"):
                    self.messages[101] = message(
                        chat, 101, "bot-cached", "source-unique-1", caption
                    )
                    return self.messages[101]
                if chat == DEST:
                    self.destinations.append(file_id)
                return message(chat, 300, file_id, "source-unique-1", caption)

        self.reader.protected = True
        self.reader.media_protected = True
        bot = CachedBot()
        worker = Worker(bot, self.store, self.cfg, Obj(client=self.reader))
        self.store.enqueue([URL], self.cfg)
        self.assertIn("Link generated", await worker.tick())
        job = self.store.job(1)
        self.assertNotIn("transfer_hashes", job)
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("Published", await worker.tick())
        self.assertEqual(bot.destinations, ["bot-cached"])

    async def test_protected_source_still_requires_user_access(self):
        self.reader.protected = True
        self.reader.can_access = False
        with self.assertRaisesRegex(Invalid, "cannot access"):
            await self.worker.check_source(SRC)
        self.assertEqual(self.bot.uploads, 0)

    async def test_protected_source_still_requires_membership(self):
        self.reader.protected = True
        self.reader.member_status = enums.ChatMemberStatus.LEFT
        with self.assertRaisesRegex(Invalid, "not a member"):
            await self.worker.check_source(SRC)
        self.assertEqual(self.bot.uploads, 0)

    async def test_protected_database_stays_blocked(self):
        self.reader.protected = True
        self.bot.protected_db = True
        self.store.enqueue([URL], self.cfg)
        self.assertIn("protected channel", await self.worker.tick())
        self.assertEqual(self.bot.uploads, 0)

    async def test_protected_database_message_stays_blocked(self):
        self.reader.protected = True
        self.store.enqueue([URL], self.cfg)
        await self.worker.tick()
        self.bot.messages[101].has_protected_content = True
        job = self.store.job(1)
        job["approved"] = True
        self.store.save(job, "Queued")
        self.assertIn("protected post", await self.worker.tick())
        self.assertEqual(self.bot.destinations, [])

    async def test_protected_cached_reference_wrong_identity_never_gets_link(self):
        class WrongBot(Bot):
            async def send_cached_media(self, chat, file_id, caption, **kwargs):
                return message(chat, 101, "wrong", "different-file", caption)

        self.reader.protected = True
        worker = Worker(WrongBot(), self.store, self.cfg, Obj(client=self.reader))
        self.store.enqueue([URL], self.cfg)
        self.assertIn("Uncertain", await worker.tick())
        self.assertIsNone(self.store.job(1)["link"])

    async def test_protected_source_requires_logged_in_user(self):
        class BotWithSource(Bot):
            async def get_chat(self, channel):
                if channel == SRC:
                    return Obj(
                        id=SRC, type=enums.ChatType.CHANNEL, has_protected_content=True
                    )
                return await super().get_chat(channel)

        worker = Worker(BotWithSource(), self.store, self.cfg)
        with self.assertRaisesRegex(Invalid, "requires a connected user account"):
            await worker.check_source(SRC)

    async def test_database_permission_is_independent(self):
        self.bot.refuse_db = True
        self.store.enqueue([URL], self.cfg)
        self.assertIn("Failed", await self.worker.tick())
        self.assertEqual(self.bot.uploads, 0)


class LoginFlow(unittest.IsolatedAsyncioTestCase):
    def test_only_this_session_temporary_downloads_are_cleaned(self):
        with tempfile.TemporaryDirectory() as root:
            own = Path(root) / (temp_prefix("session-a") + "transfer-abcd")
            other = Path(root) / (temp_prefix("session-b") + "transfer-abcd")
            own.mkdir()
            other.mkdir()
            with patch("media_transfer.tempfile.gettempdir", return_value=root):
                clear_interrupted_downloads("session-a")
            self.assertFalse(own.exists())
            self.assertTrue(other.exists())

    async def test_login_and_two_step_are_owner_session_only(self):
        class FakeClient:
            is_connected = False
            is_initialized = False

            def __init__(self, authorized=False):
                self.authorized = authorized

            async def connect(self):
                self.is_connected = True
                return self.authorized

            async def send_code(self, phone):
                return Obj(phone_code_hash="synthetic")

            async def sign_in(self, phone, code_hash, code):
                raise errors.SessionPasswordNeeded()

            async def check_password(self, password):
                assert password == "synthetic"

            async def get_me(self):
                return Obj(id=123, is_bot=False)

            async def initialize(self):
                self.is_initialized = True

            async def export_session_string(self):
                return "synthetic-session-secret"

            async def stop(self):
                self.is_initialized = self.is_connected = False

            async def disconnect(self):
                self.is_connected = False

        with tempfile.TemporaryDirectory() as tmp:
            session = UserSession(tmp, 1, "synthetic")
            with patch.object(session, "make_client", return_value=FakeClient()):
                self.assertIn("phone number", await session.begin())
                self.assertIn("login code", await session.reply("+12345678900"))
                self.assertIn("Two-step", await session.reply("12345"))
                self.assertIn("connected", await session.reply("synthetic"))
                self.assertTrue(session.client.is_initialized)
                self.assertIsNone(session.phone)
                self.assertNotIn(
                    b"synthetic-session-secret", session.session_file.read_bytes()
                )
                self.assertEqual(session.session_file.stat().st_mode & 0o777, 0o600)
                await session.close()
            with patch.object(
                session, "make_client", return_value=FakeClient(True)
            ) as factory:
                self.assertTrue(await session.restore())
                factory.assert_called_once_with("synthetic-session-secret")
                await session.close()
            session.session_file.write_bytes(b"corrupted")
            self.assertFalse(await session.restore())
