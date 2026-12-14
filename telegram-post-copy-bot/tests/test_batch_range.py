import re
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
import asyncio

from utils.batch_range import parse_batch_range
from test_batch_integration import load_batch


def parser(link):
    private = re.match(r'https://t\.me/c/(\d+)/(?:\d+/)?(\d+)', link)
    public = re.match(r'https://t\.me/([^/]+)/(?:\d+/)?(\d+)', link)
    if private:
        return '-100' + private.group(1), int(private.group(2)), 'private'
    if public:
        return public.group(1), int(public.group(2)), 'public'
    return None, None, None


class BatchRangeTests(unittest.TestCase):
    def test_inclusive_private_and_public_ranges(self):
        self.assertEqual(parse_batch_range('https://t.me/c/1234567890/7', 'https://t.me/c/1234567890/9', parser),
                         ('-1001234567890', 7, 3, 'private'))
        self.assertEqual(parse_batch_range('https://t.me/MyChannel/10', 'https://t.me/mychannel/10?single', parser),
                         ('MyChannel', 10, 1, 'public'))
        self.assertEqual(parse_batch_range('https://t.me/c/123/22/7', 'https://t.me/c/123/22/9', parser)[2], 3)

    def test_invalid_ranges_are_rejected(self):
        start = 'https://t.me/c/123/7'
        for end in ('https://t.me/c/456/9', 'https://t.me/c/123/6', 'https://t.me/c/123/0',
                    'https://example.com/c/123/9', 'https://t.me/c/123/9garbage'):
            with self.subTest(end=end), self.assertRaises(ValueError):
                parse_batch_range(start, end, parser)


class BatchInteractionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.batch = load_batch()
        self.batch.E = parser
        self.batch.get_ubot = AsyncMock(return_value=NS())
        self.batch.run_batch = AsyncMock()
        self.msg = NS(from_user=NS(id=3), chat=NS(id=3), text='', reply_text=AsyncMock())
        self.batch.Z[3] = {'step':'start'}

    async def test_two_links_in_one_message_need_no_count_prompt(self):
        self.msg.text = 'https://t.me/c/1234567890/7 https://t.me/c/1234567890/9'
        await self.batch.text_handler(None, self.msg)
        self.batch.run_batch.assert_awaited_once_with(None, self.msg, 3, 3)
        self.assertEqual(self.batch.Z[3]['sid'], 7)
        self.msg.reply_text.assert_not_awaited()

    async def test_links_in_separate_messages(self):
        self.msg.text = 'https://t.me/c/123/7'
        await self.batch.text_handler(None, self.msg)
        self.assertEqual(self.batch.Z[3]['step'], 'end')
        self.assertIn('end post link', self.msg.reply_text.await_args.args[0])
        self.msg.text = 'https://t.me/c/123/9'
        await self.batch.text_handler(None, self.msg)
        self.batch.run_batch.assert_awaited_once_with(None, self.msg, 3, 3)

    async def test_invalid_end_does_not_start_copy(self):
        self.msg.text = 'https://t.me/c/123/7 https://t.me/c/456/9'
        await self.batch.text_handler(None, self.msg)
        self.batch.run_batch.assert_not_awaited()
        self.assertIn('same channel', self.msg.reply_text.await_args.args[0])
        self.assertEqual(self.batch.Z[3]['step'], 'start')

    async def test_previous_count_still_works(self):
        self.msg.text = 'https://t.me/c/123/7'
        await self.batch.text_handler(None, self.msg)
        self.msg.text = '3'
        await self.batch.text_handler(None, self.msg)
        self.batch.run_batch.assert_awaited_once_with(None, self.msg, 3, 3)

    async def test_two_links_copy_inclusive_ids_end_to_end(self):
        batch = load_batch()
        batch.E = parser
        batch.Z[3] = {'step':'start'}
        sender = NS()
        batch.UB[3] = sender
        batch.get_ubot = AsyncMock(return_value=sender)
        batch.get_uclient = AsyncMock(return_value=NS())
        batch.get_msg = AsyncMock(return_value=NS(id=1))
        batch.process_msg = AsyncMock(return_value='Copied.')
        batch.add_active_batch = AsyncMock()
        batch.update_batch_progress = AsyncMock()
        batch.remove_active_batch = AsyncMock()
        batch.should_cancel = Mock(return_value=False)
        status=NS(id=99,edit=AsyncMock())
        self.msg.reply_text = AsyncMock(return_value=status)
        self.msg.text = 'https://t.me/c/1234567890/7 https://t.me/c/1234567890/9'
        with patch.object(batch.asyncio,'sleep',new=AsyncMock()):
            await batch.text_handler(None,self.msg)
        self.assertEqual([call.args[3] for call in batch.get_msg.await_args_list],[7,8,9])
        self.assertIn('Success: 3/3',self.msg.reply_text.await_args.args[0])

    async def test_oversized_range_can_be_retried_with_links(self):
        batch = load_batch()
        batch.PREMIUM_LIMIT = 2
        batch.ENABLE_PREMIUM = False
        batch.E = parser
        batch.get_ubot = AsyncMock(return_value=NS())
        batch.Z[3] = {'step':'start'}
        self.msg.text = 'https://t.me/c/123/7 https://t.me/c/123/9'
        await batch.text_handler(None, self.msg)
        self.assertIn('Maximum limit is 2', self.msg.reply_text.await_args.args[0])
        self.assertEqual(batch.Z[3]['step'],'start')
        batch.run_batch = AsyncMock()
        self.msg.text = 'https://t.me/c/123/7 https://t.me/c/123/8'
        await batch.text_handler(None, self.msg)
        batch.run_batch.assert_awaited_once_with(None, self.msg, 3, 2)

    async def test_cancel_waiting_range(self):
        self.batch.is_user_active = lambda uid: False
        await self.batch.cancel_cmd(None, self.msg)
        self.assertNotIn(3,self.batch.Z)


if __name__ == '__main__':
    unittest.main()
