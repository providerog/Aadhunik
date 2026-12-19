import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from pyrogram import enums

from test_file_scraper import item, target_client
from utils import batch_media, file_scraper
from utils.post_copy import CopyError


class CombinedMediaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        file_scraper._locks.clear()
        self.source = target_client()
        self.post = item(10, peer=-10055)
        self.post.caption = 'https://t.me/source_bot?start=abc'
        self.video = item(11, reply=10)
        self.video.video, self.video.photo = self.video.photo, None
        self.saved = [item(31, peer=-100123), item(32, peer=-100123)]
        self.saved[1].video, self.saved[1].photo = self.saved[1].photo, None
        self.source.get_messages = AsyncMock(side_effect=lambda peer, ids, **opts:
                                             {-10055: [self.post], -100123: self.saved, 100: [self.video]}[peer])

    async def test_preserves_original_first_and_adds_confirmed_video(self):
        with patch.object(file_scraper, '_wait_for_candidates', new=AsyncMock(return_value=[self.video])), \
             patch.object(file_scraper, '_candidates', new=AsyncMock(return_value=[self.video])), \
             patch.object(file_scraper, '_store', new=AsyncMock(side_effect=[[self.saved[0]], [self.saved[1]]])) as store, \
             patch.object(file_scraper, '_verify_delivery', new=AsyncMock()) as verify:
            anchor, link = await batch_media.prepare_media(self.source, [self.post], -10055, 'target_bot', -100123, None)
        self.assertEqual([call.args[2] for call in store.await_args_list], [[self.post], [self.video]])
        self.assertEqual((anchor, link), (0, file_scraper.make_link('target_bot', -100123, [31, 32])))
        verify.assert_awaited_once_with(self.source, 7, 200, -100123, link, self.saved, None, strict=True)

    async def test_standalone_video_blocks_even_original_upload(self):
        self.video.reply_to_message_id = None
        with patch.object(file_scraper, '_wait_for_candidates', new=AsyncMock(return_value=[self.video])), \
             patch.object(file_scraper, '_store', new=AsyncMock()) as store:
            with self.assertRaisesRegex(CopyError, 'did not link every file'):
                await batch_media.prepare_media(self.source, [self.post], -10055, 'target_bot', -100123, None)
        store.assert_not_awaited()

    async def test_text_without_media_or_link_is_reported(self):
        self.post.photo, self.post.caption, self.post.text = None, None, 'Unrelated text'
        with self.assertRaisesRegex(CopyError, 'No media or source FileBot link'):
            await batch_media.prepare_media(self.source, [self.post], -10055, 'target_bot', -100123, None)

    async def test_target_rejects_identical_file_without_reply_in_batch(self):
        delivered = item(65, peer=200, file_id=self.saved[0].photo.file_unique_id)
        with patch.object(file_scraper, '_wait_for_candidates', new=AsyncMock(return_value=[delivered])):
            with self.assertRaisesRegex(CopyError, 'Could not verify the new link'):
                await file_scraper._verify_delivery(
                    self.source, 7, 200, -100123, file_scraper.make_link('target_bot', -100123, [31]),
                    self.saved[:1], None, strict=True)
