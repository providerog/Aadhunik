import os
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from pyrogram import enums, types, utils, raw
from utils.post_copy import BOT_FILE_LIMIT, CopyError, copy_post, parse_destination


def message(id=1, **kwargs):
    return NS(id=id, chat=NS(id=-10055), media_group_id=None, text=None, caption=None,
              entities=None, caption_entities=None, **kwargs)


def media(**kwargs):
    return NS(file_size=20, file_name=None, thumbs=None, **kwargs)


class Source:
    def __init__(self, group=None):
        self.group = group
        self.paths = []

    async def get_media_group(self, chat_id, message_id):
        return self.group

    async def download_media(self, item, file_name):
        self.paths.append(file_name)
        with open(file_name, 'wb') as f:
            f.write(b'original bytes')
        return file_name


class CopyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.source = Source()
        self.sender = NS(**{f'send_{kind}': AsyncMock() for kind in (
            'message', 'photo', 'video', 'document', 'audio', 'voice', 'video_note', 'sticker', 'animation', 'media_group')})

    async def test_video_caption_entities_thumbnail_and_topic_are_preserved(self):
        entities = [types.MessageEntity(type=enums.MessageEntityType.BLOCKQUOTE, offset=0, length=4),
                    types.MessageEntity(type=enums.MessageEntityType.TEXT_LINK, offset=5, length=4, url='https://t.me/example')]
        video = media(duration=4, width=1920, height=1080, supports_streaming=True)
        video.file_name = 'original.mp4'
        video.thumbs = [NS(file_id='thumb')]
        post = message(video=video)
        post.caption = 'Quote link'
        post.caption_entities = entities
        ids = await copy_post(self.source, self.sender, post, -100123, 42)
        args, kw = self.sender.send_video.await_args
        self.assertEqual(args[0], -100123)
        self.assertEqual(kw['reply_to_message_id'], 42)
        self.assertEqual(kw['caption'], 'Quote link')
        self.assertIs(kw['caption_entities'], entities)
        self.assertEqual(kw['parse_mode'], enums.ParseMode.DISABLED)
        self.assertEqual(kw['file_name'], 'original.mp4')
        self.assertEqual(kw['width'], 1920)
        self.assertTrue(kw['thumb'].endswith('thumbnail.jpg'))
        self.assertEqual(ids, {1})
        self.assertTrue(all(not os.path.exists(path) for path in self.source.paths))

    async def test_quote_and_link_entities_serialize_through_pyrofork(self):
        entities = [types.MessageEntity(type=enums.MessageEntityType.BLOCKQUOTE, offset=0, length=5),
                    types.MessageEntity(type=enums.MessageEntityType.TEXT_LINK, offset=6, length=4,
                                        url='https://t.me/example')]
        payload = await utils.parse_text_entities(None, 'Quote link', enums.ParseMode.DISABLED, entities)
        self.assertEqual(payload['message'], 'Quote link')
        self.assertIsInstance(payload['entities'][0], raw.types.MessageEntityBlockquote)
        self.assertEqual(payload['entities'][1].url, 'https://t.me/example')

    async def test_text_preserves_entities_and_literal_markdown(self):
        post = message()
        post.text = '**literal** https://t.me/example'
        post.entities = [types.MessageEntity(type=enums.MessageEntityType.URL, offset=12, length=20)]
        await copy_post(self.source, self.sender, post, -100123)
        args, kw = self.sender.send_message.await_args
        self.assertEqual(args[1], post.text)
        self.assertIs(kw['entities'], post.entities)
        self.assertEqual(kw['parse_mode'], enums.ParseMode.DISABLED)

    async def test_album_is_sorted_and_sent_once_with_each_caption(self):
        first, second = message(10, photo=media()), message(11, photo=media())
        first.media_group_id = second.media_group_id = 'album'
        first.caption = 'original caption'
        first.caption_entities = [types.MessageEntity(type=enums.MessageEntityType.BOLD, offset=0, length=8)]
        self.source.group = [second, first]
        ids = await copy_post(self.source, self.sender, second, -100123)
        args, _ = self.sender.send_media_group.await_args
        self.assertEqual(ids, {10, 11})
        self.assertEqual(args[1][0].caption, 'original caption')
        self.assertIs(args[1][0].caption_entities, first.caption_entities)
        self.assertEqual(self.sender.send_media_group.await_count, 1)

    async def test_document_keeps_document_type(self):
        item = media()
        item.file_name = 'clip.mp4'
        await copy_post(self.source, self.sender, message(document=item), -100123)
        self.sender.send_document.assert_awaited_once()
        self.sender.send_video.assert_not_awaited()
        self.assertEqual(self.sender.send_document.await_args.kwargs['file_name'], 'clip.mp4')

    async def test_large_file_requires_premium_and_uses_it_for_destination(self):
        item = media()
        item.file_size = BOT_FILE_LIMIT + 1
        post = message(document=item)
        with self.assertRaisesRegex(CopyError, 'exceeds 2 GiB'):
            await copy_post(self.source, self.sender, post, -100123)
        premium = NS(send_document=AsyncMock())
        await copy_post(self.source, self.sender, post, -100123, 3, premium)
        self.assertEqual(premium.send_document.await_args.args[0], -100123)
        self.assertEqual(premium.send_document.await_args.kwargs['reply_to_message_id'], 3)
        self.sender.send_document.assert_not_awaited()

    async def test_unknown_formatting_buttons_and_unsupported_post_fail(self):
        post = message()
        post.text = 'text'
        post.entities = [NS(type=enums.MessageEntityType.UNKNOWN)]
        with self.assertRaisesRegex(CopyError, 'unsupported formatting'):
            await copy_post(self.source, self.sender, post, -1)
        post.entities = []
        post.reply_markup = NS()
        with self.assertRaisesRegex(CopyError, 'buttons'):
            await copy_post(self.source, self.sender, post, -1)
        with self.assertRaisesRegex(CopyError, 'type of post'):
            await copy_post(self.source, self.sender, message(poll=NS()), -1)
        self.sender.send_message.assert_not_awaited()

    async def test_album_fetch_and_upload_errors_do_not_claim_success(self):
        post = message(photo=media())
        post.media_group_id = 'album'
        self.source.group = [post]
        with self.assertRaisesRegex(CopyError, 'complete original album'):
            await copy_post(self.source, self.sender, post, -1)
        post.media_group_id = None
        self.sender.send_photo.side_effect = RuntimeError('upload failed')
        with self.assertRaisesRegex(RuntimeError, 'upload failed'):
            await copy_post(self.source, self.sender, post, -1)
        self.assertTrue(all(not os.path.exists(path) for path in self.source.paths))


class DestinationTests(unittest.TestCase):
    def test_destination_and_topic(self):
        self.assertEqual(parse_destination('-100123/42', 7), (-100123, 42))
        self.assertEqual(parse_destination(None, 7), (7, None))
        for invalid in ('abc', '-1001/x', '-1001/0', '-1001/2/3'):
            with self.subTest(invalid=invalid), self.assertRaises(CopyError):
                parse_destination(invalid, 7)


if __name__ == '__main__':
    unittest.main()
