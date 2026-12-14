import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from pyrogram import enums, raw, types, utils
from utils.link_rewrite import bot_links, rewrite_message
from utils.post_copy import BOT_FILE_LIMIT, CopyError, copy_post
from test_post_copy import Source, media, message


def length(text):
    return len(text.encode('utf-16-le')) // 2


def entity(kind, offset, size, **kwargs):
    return types.MessageEntity(type=kind, offset=offset, length=size, **kwargs)


class RewriteTests(unittest.IsolatedAsyncioTestCase):
    async def test_emoji_quote_visible_and_hidden_url_preserved(self):
        old = 'https://t.me/source_bot?start=abc'
        new = 'https://t.me/target_bot?start=longvalue'
        text = f'🙂 Quote\n{old}\nopen'
        prefix = length('🙂 Quote\n')
        hidden = prefix + length(old) + 1
        entities = [entity(enums.MessageEntityType.BLOCKQUOTE, 0, length(text)),
                    entity(enums.MessageEntityType.URL, prefix, length(old)),
                    entity(enums.MessageEntityType.TEXT_LINK, hidden, 4, url=old)]
        post = NS(text=None, caption=text, caption_entities=entities)
        self.assertEqual(bot_links(post), [old, old])
        result = rewrite_message(post, {old: new})
        self.assertEqual(result.caption, f'🙂 Quote\n{new}\nopen')
        self.assertEqual(result.caption_entities[0].length, length(result.caption))
        self.assertEqual(result.caption_entities[1].length, length(new))
        self.assertEqual(result.caption_entities[2].offset, prefix + length(new) + 1)
        self.assertEqual(result.caption_entities[2].url, new)
        self.assertEqual(entities[2].url, old)
        self.assertEqual(post.caption, text)
        payload = await utils.parse_text_entities(None, result.caption, enums.ParseMode.DISABLED, result.caption_entities)
        self.assertIsInstance(payload['entities'][0], raw.types.MessageEntityBlockquote)
        self.assertEqual(payload['entities'][2].url, new)

    async def test_plain_url_and_multiple_links_adjust_later_entities(self):
        old = 'https://t.me/old_bot?start=a'
        new = 'https://t.me/new_bot?start=longvalue'
        text = f'{old} 👋 {old} done'
        post = NS(text=text, entities=[entity(enums.MessageEntityType.BOLD, length(text)-4, 4)])
        self.assertEqual(bot_links(post), [old, old])
        result = rewrite_message(post, {old: new})
        self.assertEqual(result.text, f'{new} 👋 {new} done')
        self.assertEqual(result.entities[0].offset, length(result.text)-4)
        self.assertEqual(len(result.entities), 3)

    async def test_invalid_overlapping_formatting_fails(self):
        old = 'https://t.me/old_bot?start=a'
        new = 'https://t.me/new_bot?start=b'
        post = NS(text=old, entities=[entity(enums.MessageEntityType.URL, 0, length(old)),
                                     entity(enums.MessageEntityType.BOLD, 2, 4)])
        with self.assertRaisesRegex(CopyError, 'overlaps'):
            rewrite_message(post, {old: new})

    async def test_non_bot_links_are_unchanged(self):
        post = NS(text='https://example.com/ and https://t.me/channel/3', entities=None)
        self.assertEqual(bot_links(post), [])
        self.assertEqual(rewrite_message(post, {}).text, post.text)

    async def test_copy_uses_transformed_text_without_changing_original(self):
        old = 'https://t.me/old_bot?start=a'
        new = 'https://t.me/new_bot?start=b'
        post = NS(id=1, text=old, entities=None, media_group_id=None)
        sender = NS(send_message=AsyncMock())
        async def transform(messages):
            return [rewrite_message(message, {old: new}) for message in messages]
        self.assertEqual(await copy_post(NS(), sender, post, -100123, transform=transform), {1})
        self.assertEqual(sender.send_message.await_args.args[1], new)
        self.assertEqual(post.text, old)

    async def test_large_original_is_rejected_before_link_conversion(self):
        post = NS(id=1, text=None, caption=None, caption_entities=None, entities=None, media_group_id=None,
                  document=NS(file_size=BOT_FILE_LIMIT + 1))
        transform = AsyncMock()
        with self.assertRaisesRegex(CopyError, 'exceeds 2 GiB'):
            await copy_post(NS(), NS(), post, -100123, transform=transform)
        transform.assert_not_awaited()

    async def test_cancellation_after_conversion_prevents_publication(self):
        post = NS(id=1, text='test', entities=None, media_group_id=None)
        sender = NS(send_message=AsyncMock())
        state = {'cancelled': False}
        async def transform(messages):
            state['cancelled'] = True
            return messages
        with self.assertRaisesRegex(CopyError, 'cancelled'):
            await copy_post(NS(), sender, post, -100123, transform=transform,
                            cancelled=lambda: state['cancelled'])
        sender.send_message.assert_not_awaited()

    async def test_album_caption_link_conversion_keeps_media_group(self):
        old = 'https://t.me/old_bot?start=a'
        new = 'https://t.me/new_bot?start=b'
        first, second = message(10, photo=media()), message(11, photo=media())
        first.media_group_id = second.media_group_id = 'album'
        first.caption = '🙂 ' + old
        first.caption_entities = [entity(enums.MessageEntityType.URL, 3, length(old))]
        source, sender = Source([second, first]), NS(send_media_group=AsyncMock())
        async def transform(messages):
            return [rewrite_message(post, {old: new}) for post in messages]
        self.assertEqual(await copy_post(source, sender, first, -100123, transform=transform), {10, 11})
        album = sender.send_media_group.await_args.args[1]
        self.assertEqual(album[0].caption, '🙂 ' + new)
        self.assertEqual(album[0].caption_entities[0].offset, 3)
        self.assertEqual(first.caption, '🙂 ' + old)


if __name__ == '__main__':
    unittest.main()
