import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from pyrogram import enums, raw, types, utils

from test_batch_integration import load_batch
from test_post_copy import Source, media, message
from utils.link_rewrite import bot_links, rewrite_message
from utils.post_copy import CopyError
from utils.queue_caption import PREFIX, first_bot_link


def length(text):
    return len(text.encode('utf-16-le')) // 2


def entity(kind, offset, count, **kwargs):
    return types.MessageEntity(type=kind, offset=offset, length=count, **kwargs)


class QueueCaptionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.batch = load_batch()
        self.target = 'https://t.me/target_bot?start=first'
        self.other = 'https://t.me/other_bot?start=second'

    def settings(self, active='target_bot', channel=-100777):
        async def get(uid, key, default=None):
            return '-100123' if key == 'chat_id' else {'active': active, 'bots': {active: channel}}
        self.batch.get_user_data_key = AsyncMock(side_effect=get)

    def assert_quote(self, content, entities, url):
        self.assertEqual(content, PREFIX + url)
        self.assertEqual(entities[0].type, enums.MessageEntityType.BLOCKQUOTE)
        self.assertEqual(entities[0].offset, 0)
        self.assertEqual(entities[0].length, length(content))
        self.assertEqual(entities[1].type, enums.MessageEntityType.URL)
        self.assertEqual(entities[1].offset, length(PREFIX))
        self.assertEqual(entities[1].length, length(url))

    async def test_reading_order_beats_entity_enumeration(self):
        text = f'🙂 {self.target} then hidden'
        offset = length(f'🙂 {self.target} then ')
        post = NS(text=text, entities=[entity(enums.MessageEntityType.TEXT_LINK, offset, 6, url=self.other)])
        self.assertEqual(first_bot_link([post]), self.target)
        reverse = NS(text='hidden then ' + self.target,
                     entities=[entity(enums.MessageEntityType.TEXT_LINK, 0, 6, url=self.other)])
        self.assertEqual(first_bot_link([reverse]), self.other)

    async def test_existing_target_link_keeps_photo_and_removes_extra_text_and_buttons(self):
        self.settings()
        post = message(photo=media())
        post.caption = f'old footer\n{self.target}\n{self.other}'
        post.reply_markup = NS()
        source = Source()
        sent_bytes = []
        async def send_photo(chat_id, path, **kwargs):
            with open(path, 'rb') as file:
                sent_bytes.append(file.read())
        sender = NS(send_photo=AsyncMock(side_effect=send_photo))
        result = await self.batch.process_msg(sender, source, post, '3', 'private', 3, -10055,
                                              on_ambiguous='error', queue_format=True)
        self.assertEqual(result, 'Copied.')
        self.assertEqual(sent_bytes, [b'original bytes'])
        kwargs = sender.send_photo.await_args.kwargs
        self.assert_quote(kwargs['caption'], kwargs['caption_entities'], self.target)
        self.assertNotIn('reply_markup', kwargs)
        self.assertIn('old footer', post.caption)
        self.assertIsNotNone(post.reply_markup)
        payload = await utils.parse_text_entities(None, kwargs['caption'], enums.ParseMode.DISABLED, kwargs['caption_entities'])
        self.assertIsInstance(payload['entities'][0], raw.types.MessageEntityBlockquote)
        self.assertIsInstance(payload['entities'][1], raw.types.MessageEntityUrl)

    async def test_button_only_bot_link_is_kept_but_keyboard_is_removed(self):
        self.settings()
        post = message(photo=media())
        post.caption = 'no link in caption'
        post.reply_markup = types.InlineKeyboardMarkup([
            [types.InlineKeyboardButton('Open', url=self.target)],
            [types.InlineKeyboardButton('Other', url=self.other)],
        ])
        sender = NS(send_photo=AsyncMock())
        result = await self.batch.process_msg(sender, Source(), post, '3', 'private', 3, -10055,
                                              on_ambiguous='error', queue_format=True)
        self.assertEqual(result, 'Copied.')
        kwargs = sender.send_photo.await_args.kwargs
        self.assert_quote(kwargs['caption'], kwargs['caption_entities'], self.target)
        self.assertNotIn('reply_markup', kwargs)

    async def test_only_first_source_link_is_converted(self):
        self.settings()
        post = message()
        post.text = f'{self.other}\n{self.target}'
        sender = NS(send_message=AsyncMock())
        async def convert(source, control, owner, messages, username, channel, **kwargs):
            self.assertEqual(bot_links(messages[0]), [self.other])
            return [rewrite_message(item, {self.other: self.target}) for item in messages]
        self.batch.convert_links = AsyncMock(side_effect=convert)
        result = await self.batch.process_msg(sender, Source(), post, '3', 'private', 3, -10055,
                                              on_ambiguous='error', queue_format=True)
        self.assertEqual(result, 'Copied.')
        self.batch.convert_links.assert_awaited_once()
        args, kwargs = sender.send_message.await_args
        self.assert_quote(args[1], kwargs['entities'], self.target)
        self.assertNotIn(self.other, args[1])

    async def test_unattributed_source_still_pauses_without_publishing(self):
        self.settings()
        post = message(photo=media())
        post.caption = self.other
        sender = NS(send_photo=AsyncMock())
        self.batch.convert_links = AsyncMock(side_effect=CopyError('Queue paused to prevent mixing posts.'))
        result = await self.batch.process_msg(sender, Source(), post, '3', 'private', 3, -10055,
                                              on_ambiguous='error', queue_format=True)
        self.assertIn('prevent mixing', result)
        sender.send_photo.assert_not_awaited()

    async def test_no_link_is_skipped_before_any_media_or_target_upload(self):
        self.settings(channel=None)
        post = message(photo=media())
        post.caption = 'no bot link'
        post.reply_markup = NS()
        sender, source = NS(send_photo=AsyncMock()), Source()
        self.batch.convert_links = AsyncMock()
        result = await self.batch.process_msg(sender, source, post, '3', 'private', 3, -10055,
                                              on_ambiguous='error', queue_format=True)
        self.assertEqual(result, 'Skipped.')
        sender.send_photo.assert_not_awaited()
        self.batch.convert_links.assert_not_awaited()
        self.assertFalse(source.paths)

    async def test_no_link_is_skipped_even_without_configured_filebot(self):
        async def get(uid, key, default=None):
            return '-100123' if key == 'chat_id' else None
        self.batch.get_user_data_key = AsyncMock(side_effect=get)
        post = message()
        post.text = 'ordinary text'
        sender = NS(send_message=AsyncMock())
        result = await self.batch.process_msg(sender, Source(), post, '3', 'private', 3, -10055,
                                              on_ambiguous='error', queue_format=True)
        self.assertEqual(result, 'Skipped.')
        sender.send_message.assert_not_awaited()

    async def test_link_needs_configured_filebot_before_posting(self):
        async def get(uid, key, default=None):
            return '-100123' if key == 'chat_id' else None
        self.batch.get_user_data_key = AsyncMock(side_effect=get)
        post = message()
        post.text = self.other
        sender = NS(send_message=AsyncMock())
        result = await self.batch.process_msg(sender, Source(), post, '3', 'private', 3, -10055,
                                              on_ambiguous='error', queue_format=True)
        self.assertIn('/filebot add', result)
        sender.send_message.assert_not_awaited()

    async def test_video_metadata_is_preserved_with_quoted_link(self):
        self.settings()
        video = media(duration=12, width=1920, height=1080, supports_streaming=True)
        video.file_name = 'original.mp4'
        post = message(video=video)
        post.caption = f'previous caption\n{self.target}'
        sender = NS(send_video=AsyncMock())
        result = await self.batch.process_msg(sender, Source(), post, '3', 'private', 3, -10055,
                                              on_ambiguous='error', queue_format=True)
        self.assertEqual(result, 'Copied.')
        kwargs = sender.send_video.await_args.kwargs
        self.assert_quote(kwargs['caption'], kwargs['caption_entities'], self.target)
        self.assertEqual((kwargs['file_name'], kwargs['duration'], kwargs['width'], kwargs['height']),
                         ('original.mp4', 12, 1920, 1080))

    async def test_album_gets_one_caption_and_preserves_all_media(self):
        self.settings()
        first, second = message(10, photo=media()), message(11, photo=media())
        first.media_group_id = second.media_group_id = 'album'
        first.invert_media = second.invert_media = True
        first.has_media_spoiler = True
        first.caption = 'extra information'
        second.caption = self.target + '\nother footer'
        first.reply_markup = NS()
        sender, source = NS(send_media_group=AsyncMock()), Source([second, first])
        result = await self.batch.process_msg(sender, source, second, '3', 'private', 3, -10055,
                                              on_ambiguous='error', queue_format=True)
        self.assertEqual(result, 'Copied.')
        album = sender.send_media_group.await_args.args[1]
        self.assertEqual(len(album), 2)
        self.assertFalse(album[0].caption)
        self.assert_quote(album[1].caption, album[1].caption_entities, self.target)
        self.assertTrue(album[0].has_spoiler)
        self.assertTrue(sender.send_media_group.await_args.kwargs['invert_media'])
        self.assertEqual(first.caption, 'extra information')
        self.assertEqual(second.caption, self.target + '\nother footer')

    async def test_converted_link_remains_on_its_original_album_item(self):
        self.settings()
        first, second = message(10, photo=media()), message(11, photo=media())
        first.media_group_id = second.media_group_id = 'album'
        first.caption, second.caption = 'extra text', self.other + '\nfooter'
        sender, source = NS(send_media_group=AsyncMock()), Source([second, first])
        async def convert(source, control, owner, messages, username, channel, **kwargs):
            self.assertEqual(bot_links(messages[0]), [])
            self.assertEqual(bot_links(messages[1]), [self.other])
            return [rewrite_message(item, {self.other: self.target}) for item in messages]
        self.batch.convert_links = AsyncMock(side_effect=convert)
        result = await self.batch.process_msg(sender, source, second, '3', 'private', 3, -10055)
        self.assertEqual(result, 'Copied.')
        album = sender.send_media_group.await_args.args[1]
        self.assertFalse(album[0].caption)
        self.assert_quote(album[1].caption, album[1].caption_entities, self.target)

    async def test_album_first_link_follows_source_media_order(self):
        self.settings()
        first, second = message(10, photo=media()), message(11, photo=media())
        first.media_group_id = second.media_group_id = 'album'
        first.caption, second.caption = self.other, self.target
        sender, source = NS(send_media_group=AsyncMock()), Source([second, first])
        async def convert(source, control, owner, messages, username, channel, **kwargs):
            self.assertEqual(bot_links(messages[0]), [self.other])
            self.assertEqual(bot_links(messages[1]), [])
            return [rewrite_message(item, {self.other: self.target}) for item in messages]
        self.batch.convert_links = AsyncMock(side_effect=convert)
        result = await self.batch.process_msg(sender, source, second, '3', 'private', 3, -10055,
                                              on_ambiguous='error', queue_format=True)
        self.assertEqual(result, 'Copied.')
        self.batch.convert_links.assert_awaited_once()
        self.assert_quote(sender.send_media_group.await_args.args[1][0].caption,
                          sender.send_media_group.await_args.args[1][0].caption_entities, self.target)

    async def test_single_mode_keeps_media_and_only_the_quoted_bot_link(self):
        self.settings()
        post = message(photo=media())
        post.caption = f'original text\n{self.target}\noriginal footer'
        post.reply_markup = NS()
        sender = NS(send_photo=AsyncMock())
        result = await self.batch.process_msg(sender, Source(), post, '3', 'private', 3, -10055)
        self.assertEqual(result, 'Copied.')
        kwargs = sender.send_photo.await_args.kwargs
        self.assert_quote(kwargs['caption'], kwargs['caption_entities'], self.target)
        self.assertNotIn('reply_markup', kwargs)
        self.assertIn('original text', post.caption)

    async def test_batch_mode_skips_text_without_bot_link(self):
        self.settings()
        uid = 3
        sender, source = NS(send_message=AsyncMock()), Source()
        post = message()
        post.text = 'original plain text'
        self.batch.Z[uid] = {'step': 'count', 'cid': -10055, 'sid': 1, 'lt': 'private'}
        self.batch.UB[uid] = sender
        self.batch.get_uclient = AsyncMock(return_value=source)
        self.batch.get_msg = AsyncMock(return_value=post)
        self.batch.add_active_batch = AsyncMock()
        self.batch.update_batch_progress = AsyncMock()
        self.batch.remove_active_batch = AsyncMock()
        self.batch.should_cancel = lambda uid: False
        status = NS(id=7, edit=AsyncMock())
        request = NS(chat=NS(id=uid), reply_text=AsyncMock(return_value=status))
        with patch.object(self.batch.asyncio, 'sleep', new=AsyncMock()):
            await self.batch.run_batch(None, request, uid, 1)
        sender.send_message.assert_not_awaited()
        self.assertIn('Success: 0/1; Skipped: 1', request.reply_text.await_args.args[0])

    async def test_single_mode_converts_only_first_link(self):
        self.settings()
        post = message(video=media(duration=12, width=100, height=200, supports_streaming=True))
        post.caption = f'extra text\n{self.other}\n{self.target}'
        sender = NS(send_video=AsyncMock())
        async def convert(source, control, owner, messages, username, channel, **kwargs):
            self.assertEqual(bot_links(messages[0]), [self.other])
            return [rewrite_message(item, {self.other: self.target}) for item in messages]
        self.batch.convert_links = AsyncMock(side_effect=convert)
        result = await self.batch.process_msg(sender, Source(), post, '3', 'private', 3, -10055)
        self.assertEqual(result, 'Copied.')
        kwargs = sender.send_video.await_args.kwargs
        self.assert_quote(kwargs['caption'], kwargs['caption_entities'], self.target)
        self.assertNotIn(self.other, kwargs['caption'])

    async def test_single_mode_skips_media_without_bot_link(self):
        self.settings()
        post = message(photo=media())
        post.caption = 'ordinary caption'
        sender = NS(send_photo=AsyncMock())
        result = await self.batch.process_msg(sender, Source(), post, '3', 'private', 3, -10055)
        self.assertEqual(result, 'Skipped.')
        sender.send_photo.assert_not_awaited()

    async def test_batch_skips_a_no_link_album_once_and_counts_each_post(self):
        self.settings()
        uid = 3
        first, second = message(10, photo=media()), message(11, photo=media())
        first.media_group_id = second.media_group_id = 'album'
        first.caption, second.caption = 'no bot link', 'other text'
        source = Source([first, second])
        source.get_messages = AsyncMock(wraps=source.get_messages)
        sender = NS(send_media_group=AsyncMock())
        self.batch.Z[uid] = {'step': 'count', 'cid': -10055, 'sid': 10, 'lt': 'private'}
        self.batch.UB[uid] = sender
        self.batch.get_uclient = AsyncMock(return_value=source)
        self.batch.get_msg = AsyncMock(side_effect=lambda c, u, i, mid, lt: {10: first, 11: second}[mid])
        self.batch.add_active_batch = AsyncMock()
        self.batch.update_batch_progress = AsyncMock()
        self.batch.remove_active_batch = AsyncMock()
        self.batch.should_cancel = lambda uid: False
        status = NS(id=7, edit=AsyncMock())
        request = NS(chat=NS(id=uid), reply_text=AsyncMock(return_value=status))
        with patch.object(self.batch.asyncio, 'sleep', new=AsyncMock()):
            await self.batch.run_batch(None, request, uid, 2)
        source.get_messages.assert_awaited_once()
        self.batch.get_msg.assert_awaited_once()
        sender.send_media_group.assert_not_awaited()
        self.assertIn('Success: 0/2; Skipped: 2', request.reply_text.await_args.args[0])


if __name__ == '__main__':
    unittest.main()
