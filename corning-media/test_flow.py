import base64
import tempfile
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import patch

from pyrogram import enums, errors, types

from app import command, settings
from mapping import Invalid, caption, link_for
from queue_store import Store
from worker import Worker

SRC, DEST, A, B = range(-1001234567890, -1001234567894, -1)
URL = "https://t.me/c/1234567890/"
TEXT = "😊 bold\n**literal**"


class Telegram:
    def __init__(self):
        self.messages = {}
        self.protected = False
        self.album = False
        self.error = None

    async def get_chat(self, c):
        return Obj(
            id=c, type=enums.ChatType.CHANNEL, has_protected_content=self.protected
        )

    async def get_chat_member(self, c, u):
        return Obj(
            status=enums.ChatMemberStatus.ADMINISTRATOR,
            privileges=Obj(can_post_messages=True),
            user=Obj(
                is_bot=True, id=u, username="examplebot" if c == A else "otherbot"
            ),
        )

    async def get_messages(self, c, i, replies):
        if c == SRC:
            return self.msg(c, i, str(i), TEXT)
        return [self.messages[c, k] for k in i]

    def msg(self, c, i, file, text):
        return types.Message(
            id=i,
            chat=types.Chat(id=c, type=enums.ChatType.CHANNEL),
            photo=Obj(file_id=file, file_unique_id=file),
            caption=text,
            media_group_id=88 if self.album else None,
            caption_entities=[
                types.MessageEntity(
                    type=enums.MessageEntityType.BOLD, offset=3, length=4
                )
            ],
        )

    async def get_media_group(self, c, i):
        return [self.msg(c, k, str(k), TEXT) for k in (2, 1)]

    async def send_cached_media(self, c, file, caption, **kwargs):
        if self.error:
            exc, self.error = self.error, None
            raise exc
        i = 101 + sum(chat == c for chat, _ in self.messages)
        self.messages[c, i] = self.msg(c, i, file, caption)
        return self.messages[c, i]

    async def send_media_group(self, c, parts):
        return [await self.send_cached_media(c, p.media, p.caption) for p in parts]


class Flow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = tmp.name + "/state"
        self.tg = Telegram()
        with (
            open(".env.example") as f,
            patch.dict("os.environ", dict(line.strip().split("=", 1) for line in f)),
            patch.dict(
                "os.environ",
                API_ID="1",
                API_HASH="fake",
                BOT_TOKEN="fake",
                SOURCE_CHANNELS=str(SRC),
                DESTINATION_CHANNEL=str(DEST),
                CORNING_BINDINGS=f"ExampleBot:111111111:{A},OtherBot:222222222:{B}",
            ),
        ):
            self.cfg = settings()
        self.restart()
        self.cmd(f"/filebot add @ExampleBot {A}")
        self.cmd("/filebot use @ExampleBot")

    def restart(self):
        self.s = Store(self.path)
        self.addCleanup(self.s.sql.close)
        self.w = Worker(self.tg, self.s, self.cfg)

    def cmd(self, text):
        return command(self.s, self.cfg, text)

    async def test_bulk(self):
        self.cmd(" ".join(URL + str(i) for i in range(1, 21)))
        self.cmd("/queue pause")
        self.restart()
        self.assertIsNone(await self.w.tick())
        self.cmd("/queue resume")
        for i in range(1, 21):
            await self.w.tick()
            self.assertNotIn((DEST, 100 + i), self.tg.messages)
            self.cmd(f"/confirm {i}")
            await self.w.tick()
            msg = self.tg.messages[DEST, 100 + i]
            self.assertEqual(msg.photo.file_id, str(i))
            token = msg.caption.split("?start=")[1]
            self.assertEqual(
                base64.urlsafe_b64decode(token + "==="),
                f"get-{(100 + i) * abs(A)}".encode(),
            )

    async def test_binding(self):
        with self.assertRaises(Invalid):
            self.cmd(f"/filebot add @ExampleBot {B}")
        self.cmd(URL + "1")
        self.assertIn("duplicate", self.cmd(URL + "1"))
        self.cmd(f"/filebot add @OtherBot {B}")
        self.cmd("/filebot use @OtherBot")
        self.cmd(URL + "2")
        await self.w.tick()
        self.cmd("/preview")
        await self.w.tick()
        self.cmd("/confirm 1")
        await self.w.tick()
        await self.w.tick()
        self.assertEqual(self.tg.messages[A, 101].photo.file_id, "1")
        self.assertEqual(self.tg.messages[B, 101].photo.file_id, "2")
        self.assertIn("otherbot", self.s.job(2)["link"])

    async def test_album(self):
        self.tg.album = True
        self.cmd(URL + "2 " + URL + "1")
        await self.w.tick()
        self.cmd("/confirm 1")
        await self.w.tick()
        self.assertEqual(self.s.job(1)["published"], [101, 102])
        self.assertEqual(self.tg.messages[DEST, 101].photo.file_id, "1")
        self.assertIn("duplicate", await self.w.tick())
        with self.assertRaises(Invalid):
            link_for("bot", A, [101, 103])

    async def test_old_receipt(self):
        self.cmd(URL + "1")
        await self.w.tick()
        job = self.s.job(1)
        self.tg.messages[A, 88] = self.tg.msg(A, 88, "1", TEXT)
        job.update(uploads=[88], token=None, link=None)
        self.s.save(job, "Queued")
        self.assertIn("receipt mismatch", await self.w.tick())

    async def test_tamper(self):
        self.cmd(URL + "1")
        await self.w.tick()
        self.tg.messages[A, 101].photo.file_unique_id = "wrong"
        self.cmd("/confirm 1")
        self.assertIn("Failed", await self.w.tick())
        self.assertNotIn((DEST, 101), self.tg.messages)

    async def test_route_change_blocks_queued_job(self):
        self.cmd(URL + "1")
        self.cmd("/destination set -1001234567894")
        self.assertIn("route disabled", await self.w.tick())
        self.assertEqual(self.s.job(1)["dest"], DEST)
        self.assertFalse(self.tg.messages)

    async def test_recovery(self):
        self.cmd(URL + "1")
        self.tg.error = errors.FloodWait(0)
        with patch("worker.link_for", side_effect=Invalid("link failed")):
            self.assertIn("Failed", await self.w.tick())
        self.restart()
        self.cmd("/queue resolve 1")
        self.assertIn("Link generated", await self.w.tick())
        self.assertNotIn((A, 102), self.tg.messages)
        self.s.save(self.s.job(1), "Publishing")
        self.restart()
        self.assertEqual(self.s.job(1)["status"], "Uncertain")
        self.assertIsNone(await self.w.tick())

    async def test_protection_and_timeout(self):
        self.cmd(URL + "1 " + URL + "2")
        self.tg.protected = True
        self.assertIn("protected", await self.w.tick())
        self.tg.protected = False
        self.tg.error = TimeoutError()
        self.assertIn("Uncertain", await self.w.tick())
        self.cmd("/queue resolve 2 retry")
        self.assertIn("Link generated", await self.w.tick())

    def test_caption(self):
        m = self.tg.msg(SRC, 1, "file", TEXT)
        fields = caption(m, "abc", "before")
        self.assertEqual(fields["caption"], "abc\n\n" + TEXT)
        self.assertEqual(fields["caption_entities"][0].offset, 8)
        self.assertEqual(m.caption_entities[0].offset, 3)
