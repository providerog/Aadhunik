import asyncio
import importlib.util
import re
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from pyrogram import enums, raw
from pyrogram.parser.html import HTML
from utils import file_scraper, maintenance
from utils.post_copy import CopyError
from test_batch_integration import load_batch
from test_file_scraper import item as file_item
from test_post_copy import Source, message as source_message


def load_queue():
    app = NS(on_message=lambda *a, **kw: lambda fn: fn,
             on_callback_query=lambda *a, **kw: lambda fn: fn, send_message=AsyncMock())
    def parse(link):
        match = re.match(r'https://t\.me/(?:c/(\d+)|([a-z_]+))/(\d+)', link)
        return ((f'-100{match.group(1)}' if match.group(1) else match.group(2)),
                int(match.group(3)), 'private' if match.group(1) else 'public') if match else (None,None,None)
    batch = NS(E=parse, Z={}, is_user_active=lambda uid: False, get_ubot=AsyncMock(return_value=NS()),
               get_uclient=AsyncMock(return_value=NS()), get_msg=AsyncMock(), process_msg=AsyncMock())
    settings = NS(active_conversations={})
    modules = {'config':NS(OWNER_ID=[7]), 'shared_client':NS(app=app), 'plugins':NS(batch=batch, settings=settings),
               'plugins.batch':batch, 'plugins.settings':settings, 'utils.custom_filters':NS(get_user_step=lambda uid: None)}
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('queue_under_test', 'plugins/queue.py')
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
        finally:
            sys.modules.pop(spec.name, None)
    return module, batch, app


def message(text=None, command=None, owner=7, message_id=1, **kwargs):
    return NS(id=message_id, text=text, command=command or ['queue'], from_user=NS(id=owner), chat=NS(id=owner),
              entities=None, reply_text=AsyncMock(), **kwargs)


async def eventually(predicate):
    for _ in range(200):
        if predicate():
            return
        await asyncio.sleep(0.005)
    raise AssertionError('Timed out waiting for queue state')


class QueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.plugin, self.batch, self.app = load_queue()

    def tearDown(self):
        maintenance.end_work(('copy', 7))

    def test_multiple_links_keep_order_and_invalid_input_is_rejected(self):
        items = self.plugin.parse_input(message(text='https://t.me/example/7\nhttps://t.me/c/123/9'))
        self.assertEqual([item.value[1] for item in items], [7, 9])
        with self.assertRaisesRegex(ValueError, 'valid post links'):
            self.plugin.parse_input(message(text='https://t.me/example/7\ninvalid'))

    def test_forwarded_post_is_one_queue_item(self):
        post = message(text='post text', forward_origin=NS(message_id=3, chat=NS(id=-100123)))
        items = self.plugin.parse_input(post)
        self.assertEqual(items[0].kind, 'message')
        self.assertIs(items[0].value, post)

    async def test_received_posts_are_sorted_and_processed_one_at_a_time(self):
        state = self.plugin.OwnerQueue(7, NS(), NS())
        self.plugin.queues[7] = state
        self.assertTrue(maintenance.begin_work(('copy', 7)))
        entered, release = asyncio.Event(), asyncio.Event()
        async def fetch(sender, source, chat, post_id, kind):
            return NS(id=post_id, chat=NS(id=chat), media_group_id=None)
        async def process(*args, **kwargs):
            if args[2].id == 1:
                entered.set()
                await release.wait()
            self.assertEqual(kwargs['on_ambiguous'], 'auto')
            self.assertTrue(kwargs['queue_format'])
            return 'Copied.'
        self.batch.get_msg.side_effect = fetch
        self.batch.process_msg.side_effect = process
        worker = asyncio.create_task(self.plugin._worker(state))
        try:
            # Handler delivery can race; message IDs preserve the owner's order.
            await self.plugin.queue_input(None, message(text='https://t.me/another/3', message_id=12))
            await self.plugin.queue_input(None, message(text='https://t.me/example/1\nhttps://t.me/example/2', message_id=11))
            self.batch.process_msg.assert_not_awaited()
            await self.plugin.queue_command(None, message(command=['queue','done']))
            await asyncio.wait_for(entered.wait(), 1)
            self.assertEqual(self.batch.process_msg.await_count, 1)
            self.assertFalse(maintenance.begin_update())
            release.set()
            await asyncio.wait_for(worker, 1)
            self.assertEqual([call.args[2].id for call in self.batch.process_msg.await_args_list], [1, 2, 3])
            self.assertNotIn(7, self.plugin.queues)
        finally:
            release.set()
            if not worker.done():
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    async def test_ambiguous_post_pauses_and_owner_can_skip(self):
        state = self.plugin.OwnerQueue(7, NS(), NS(), closed=True)
        self.plugin.queues[7] = state
        maintenance.begin_work(('copy', 7))
        state.pending.extend([self.plugin.QueueItem('link', ('example', 1, 'public')),
                              self.plugin.QueueItem('link', ('example', 2, 'public'))])
        async def fetch(sender, source, chat, post_id, kind):
            return NS(id=post_id, chat=NS(id=chat), media_group_id=None)
        self.batch.get_msg.side_effect = fetch
        self.batch.process_msg.side_effect = ['Error: cannot verify media', 'Copied.']
        worker = asyncio.create_task(self.plugin._worker(state))
        try:
            await eventually(lambda: state.paused)
            self.assertEqual(self.batch.process_msg.await_count, 1)
            self.assertEqual(len(state.pending), 2)
            await self.plugin.queue_command(None, message(command=['queue','skip']))
            await asyncio.wait_for(worker, 1)
            self.assertEqual(state.skipped, 1)
            self.assertEqual(state.success, 1)
            self.assertEqual(self.batch.process_msg.await_count, 2)
        finally:
            if not worker.done():
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    async def test_retry_reprocesses_only_paused_post(self):
        state = self.plugin.OwnerQueue(7, NS(), NS(), closed=True)
        self.plugin.queues[7] = state
        maintenance.begin_work(('copy', 7))
        state.pending.append(self.plugin.QueueItem('link', ('example', 1, 'public')))
        self.batch.get_msg.return_value = NS(id=1, chat=NS(id='example'), media_group_id=None)
        self.batch.process_msg.side_effect = ['Error: access', 'Copied.']
        worker = asyncio.create_task(self.plugin._worker(state))
        try:
            await eventually(lambda: state.paused)
            await self.plugin.queue_command(None, message(command=['queue','retry']))
            await asyncio.wait_for(worker, 1)
            self.assertEqual(self.batch.process_msg.await_count, 2)
            self.assertEqual(state.success, 1)
        finally:
            if not worker.done():
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    async def test_forwarded_post_uses_original_and_deduplicates_album(self):
        state = self.plugin.OwnerQueue(7, NS(), NS())
        origin = NS(message_id=10, chat=NS(id=-100123))
        first = message(text='caption', forward_origin=origin)
        original = NS(id=10, chat=NS(id=-100123), media_group_id='album')
        self.batch.get_msg.return_value = original
        self.batch.process_msg.return_value = 'Copied.'
        item = self.plugin.QueueItem('message', first)
        self.assertEqual(await self.plugin._process(state, item), 'Copied.')
        self.assertEqual(await self.plugin._process(state, item), 'Copied.')
        self.batch.process_msg.assert_awaited_once()
        self.assertIs(self.batch.process_msg.await_args.kwargs['post_source'], state.source)

    async def test_skipped_album_is_not_reprocessed_or_counted_as_copied(self):
        state = self.plugin.OwnerQueue(7, NS(), NS(), closed=True)
        self.plugin.queues[7] = state
        maintenance.begin_work(('copy', 7))
        state.pending.extend([self.plugin.QueueItem('link', ('example', 10, 'public')),
                              self.plugin.QueueItem('link', ('example', 11, 'public'))])
        async def fetch(sender, source, chat, post_id, kind):
            return NS(id=post_id, chat=NS(id=chat), media_group_id='album')
        self.batch.get_msg.side_effect = fetch
        self.batch.process_msg.return_value = 'Skipped.'
        await self.plugin._worker(state)
        self.assertEqual(state.skipped, 2)
        self.assertEqual(state.success, 0)
        self.batch.process_msg.assert_awaited_once()
        self.assertIn('skipped: 2', self.app.send_message.await_args.args[1])

    async def test_skipped_post_does_not_pause_next_post(self):
        state = self.plugin.OwnerQueue(7, NS(), NS(), closed=True)
        self.plugin.queues[7] = state
        maintenance.begin_work(('copy', 7))
        state.pending.extend([self.plugin.QueueItem('link', ('example', 1, 'public')),
                              self.plugin.QueueItem('link', ('example', 2, 'public'))])
        async def fetch(sender, source, chat, post_id, kind):
            return NS(id=post_id, chat=NS(id=chat), media_group_id=None)
        self.batch.get_msg.side_effect = fetch
        self.batch.process_msg.side_effect = ['Skipped.', 'Copied.']
        await self.plugin._worker(state)
        self.assertEqual((state.success, state.skipped), (1, 1))
        self.assertFalse(state.paused)

    async def test_worker_skips_then_publishes_quoted_link_end_to_end(self):
        actual = load_batch()
        self.plugin.batch = actual
        uid = 7
        target = 'https://t.me/target_bot?start=abc'
        skipped, copied = source_message(1), source_message(2)
        skipped.text, copied.text = 'no link here', 'extra text ' + target
        async def get_setting(owner, key, default=None):
            return '-100123' if key == 'chat_id' else {'active':'target_bot', 'bots':{'target_bot':-100777}}
        actual.get_user_data_key = AsyncMock(side_effect=get_setting)
        actual.get_msg = AsyncMock(side_effect=[skipped, copied])
        sender = NS(send_message=AsyncMock())
        state = self.plugin.OwnerQueue(uid, Source(), sender, closed=True)
        self.plugin.queues[uid] = state
        maintenance.begin_work(('copy', uid))
        state.pending.extend([self.plugin.QueueItem('link', ('example', 1, 'public')),
                              self.plugin.QueueItem('link', ('example', 2, 'public'))])
        await self.plugin._worker(state)
        self.assertEqual((state.success, state.skipped), (1, 1))
        sender.send_message.assert_awaited_once()
        self.assertEqual(sender.send_message.await_args.args[1], 'Here is your link🖇️:\n\n' + target)

    async def test_queue_automatically_processes_linked_files_one_post_at_a_time(self):
        actual = load_batch()
        self.plugin.batch = actual
        events, saved = [], {}
        candidates = {10: [file_item(11, reply=10)], 20: [file_item(21, reply=20)]}
        admin = NS(status=enums.ChatMemberStatus.ADMINISTRATOR, privileges=NS(can_post_messages=True))
        posts = {
            1: NS(id=1, chat=NS(id='example'), media_group_id=None, text='https://t.me/source_bot?start=a', entities=None),
            2: NS(id=2, chat=NS(id='example'), media_group_id=None, text='https://t.me/source_bot?start=b', entities=None),
        }
        async def get_setting(owner, key, default=None):
            return '-100123' if key == 'chat_id' else {'active': 'target_bot', 'bots': {'target_bot': -100777}}
        async def get_chat(value):
            if value == 'target_bot':
                return NS(id=200, type=enums.ChatType.BOT)
            if value == -100777:
                return NS(id=-100777, type=enums.ChatType.CHANNEL)
            return NS(id=100, type=enums.ChatType.BOT)
        async def send_request(peer, text):
            if peer == 200:
                events.append('verify')
                return NS(id=40 + len(saved))
            events.append(text)
            return NS(id=10 if text.endswith('a') else 20)
        async def download(source, message, kind, directory):
            events.append(f'download:{message.id}')
            return '/tmp/synthetic-file', None
        async def upload(channel, path, **kwargs):
            mid = 31 + len(saved)
            saved[mid] = file_item(mid, peer=channel)
            return saved[mid]
        async def get_messages(peer, ids, **kwargs):
            available = [value for values in candidates.values() for value in values] if peer == 100 else list(saved.values())
            return [value for value in available if value.id in ids]
        async def send_post(destination, text, **kwargs):
            events.append('post')
        source = NS(get_me=AsyncMock(return_value=NS(id=7, is_bot=False)),
                    get_chat=AsyncMock(side_effect=get_chat), get_chat_member=AsyncMock(return_value=admin),
                    send_message=AsyncMock(side_effect=send_request), send_photo=AsyncMock(side_effect=upload),
                    get_messages=AsyncMock(side_effect=get_messages))
        sender = NS(send_message=AsyncMock(side_effect=send_post))
        actual.get_user_data_key = AsyncMock(side_effect=get_setting)
        actual.get_msg = AsyncMock(side_effect=lambda sender, source, chat, mid, kind: posts[mid])
        state = self.plugin.OwnerQueue(7, source, sender, closed=True)
        self.plugin.queues[7] = state
        maintenance.begin_work(('copy', 7))
        state.pending.extend([self.plugin.QueueItem('link', ('example', 1, 'public')),
                              self.plugin.QueueItem('link', ('example', 2, 'public'))])
        async def wait_for_files(source, peer, request_id, cancelled):
            if peer == 200:
                stored = saved[request_id - 10]
                return [file_item(request_id + 5, peer=200, file_id=stored.photo.file_unique_id)]
            return candidates[request_id]

        with patch.object(file_scraper, '_download', new=download), \
             patch.object(file_scraper, '_wait_for_candidates', new=wait_for_files), \
             patch.object(file_scraper, '_candidates', new=AsyncMock(side_effect=lambda s, p, i: candidates[i])):
            await self.plugin._worker(state)
        self.assertEqual((state.success, state.skipped), (2, 0))
        self.assertEqual(events, ['/start a', 'download:11', 'verify', 'post', '/start b', 'download:21', 'verify', 'post'])
        self.assertIn(file_scraper.make_link('target_bot', -100777, [31]), sender.send_message.await_args_list[0].args[1])
        self.assertIn(file_scraper.make_link('target_bot', -100777, [32]), sender.send_message.await_args_list[1].args[1])

    async def test_received_post_uses_control_bot_and_hidden_albums_fail(self):
        state = self.plugin.OwnerQueue(7, NS(), NS())
        received = message(text='text')
        self.batch.process_msg.return_value = 'Copied.'
        await self.plugin._process(state, self.plugin.QueueItem('message', received))
        self.assertIs(self.batch.process_msg.await_args.kwargs['post_source'], self.app)
        received.media_group_id = 'album'
        with self.assertRaisesRegex(CopyError, 'complete forwarded album'):
            await self.plugin._resolve(state, self.plugin.QueueItem('message', received))

    async def test_nonowner_and_closed_queue_cannot_add(self):
        state = self.plugin.OwnerQueue(7, NS(), NS(), closed=True)
        self.plugin.queues[7] = state
        await self.plugin.queue_input(None, message(text='https://t.me/example/1', owner=8))
        request = message(text='https://t.me/example/1')
        await self.plugin.queue_input(None, request)
        self.assertEqual(len(state.pending), 0)
        self.assertIn('closed', request.reply_text.await_args.args[0])

    async def test_start_requires_clients_and_owner(self):
        outsider = message(command=['queue'], owner=8)
        await self.plugin.queue_command(None, outsider)
        outsider.reply_text.assert_not_awaited()
        self.batch.get_uclient.return_value = None
        owner = message(command=['queue'])
        await self.plugin.queue_command(None, owner)
        self.assertIn('/setbot and /login', owner.reply_text.await_args.args[0])
        self.assertNotIn(7, self.plugin.queues)
        self.assertFalse(maintenance.is_working(('copy', 7)))

    async def test_start_add_and_finish_through_commands(self):
        self.batch.get_msg.return_value = NS(id=1, chat=NS(id='example'), media_group_id=None)
        self.batch.process_msg.return_value = 'Copied.'
        await self.plugin.queue_command(None, message(command=['queue']))
        state = self.plugin.queues[7]
        await self.plugin.queue_input(None, message(text='https://t.me/example/1'))
        await self.plugin.queue_command(None, message(command=['queue','done']))
        await asyncio.wait_for(state.task, 1)
        self.assertEqual(state.success, 1)
        self.assertNotIn(7, self.plugin.queues)
        self.assertIn('Queue finished', self.app.send_message.await_args.args[1])

    async def test_queue_buttons_call_existing_actions_and_reject_other_users(self):
        start = message(command=['queue'])
        await self.plugin.queue_command(None, start)
        parsed = await HTML(None).parse(start.reply_text.await_args.args[0])
        self.assertTrue(any(isinstance(entity, raw.types.MessageEntityBlockquote) for entity in parsed['entities']))
        self.assertEqual([button.callback_data for button in
                          start.reply_text.await_args.kwargs['reply_markup'].inline_keyboard[0]],
                         ['qctl:done', 'qctl:status'])
        state = self.plugin.queues[7]
        await self.plugin.queue_input(None, message(text='https://t.me/example/1'))
        self.batch.get_msg.return_value = NS(id=1, chat=NS(id='example'), media_group_id=None)
        self.batch.process_msg.return_value = 'Copied.'
        reply = NS(chat=NS(id=7), reply_text=AsyncMock())
        forbidden = NS(from_user=NS(id=8), message=reply, data='qctl:done', answer=AsyncMock())
        await self.plugin.queue_control_callback(None, forbidden)
        self.assertFalse(state.closed)
        self.assertTrue(forbidden.answer.await_args.kwargs['show_alert'])
        query = NS(from_user=NS(id=7), message=reply, data='qctl:done', answer=AsyncMock())
        await self.plugin.queue_control_callback(None, query)
        await asyncio.wait_for(state.task, 1)
        self.assertEqual(state.success, 1)
        query.answer.assert_awaited_once()

    async def test_paused_queue_notification_has_retry_and_skip_buttons(self):
        state = self.plugin.OwnerQueue(7, NS(), NS(), closed=True)
        self.plugin.queues[7] = state
        maintenance.begin_work(('copy', 7))
        state.pending.append(self.plugin.QueueItem('link', ('example', 1, 'public')))
        self.batch.get_msg.return_value = NS(id=1, chat=NS(id='example'), media_group_id=None)
        self.batch.process_msg.return_value = 'Error: cannot verify media'
        worker = asyncio.create_task(self.plugin._worker(state))
        try:
            await eventually(lambda: state.paused)
            keyboard = self.app.send_message.await_args.kwargs['reply_markup']
            self.assertEqual([button.callback_data for button in keyboard.inline_keyboard[0]],
                             ['qctl:retry', 'qctl:skip'])
            query = NS(from_user=NS(id=7), message=NS(chat=NS(id=7), reply_text=AsyncMock()),
                       data='qctl:skip', answer=AsyncMock())
            await self.plugin.queue_control_callback(None, query)
            await asyncio.wait_for(worker, 1)
            self.assertEqual(state.skipped, 1)
        finally:
            if not worker.done():
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

    async def test_notification_failure_does_not_discard_other_posts(self):
        state = self.plugin.OwnerQueue(7, NS(), NS(), closed=True)
        self.plugin.queues[7] = state
        maintenance.begin_work(('copy', 7))
        state.pending.extend([self.plugin.QueueItem('link', ('example', 1, 'public')),
                              self.plugin.QueueItem('link', ('example', 2, 'public'))])
        async def fetch(sender, source, chat, post_id, kind):
            return NS(id=post_id, chat=NS(id=chat), media_group_id=None)
        self.batch.get_msg.side_effect = fetch
        self.batch.process_msg.return_value = 'Copied.'
        self.app.send_message.side_effect = [OSError('offline'), None]
        await self.plugin._worker(state)
        self.assertEqual(state.success, 2)

    async def test_start_rejects_active_settings_conversation(self):
        self.plugin.active_conversations[7] = {'type': 'setchat'}
        try:
            owner = message(command=['queue'])
            await self.plugin.queue_command(None, owner)
            self.assertIn('settings conversation', owner.reply_text.await_args.args[0])
            self.assertNotIn(7, self.plugin.queues)
        finally:
            self.plugin.active_conversations.pop(7, None)

    async def test_stop_cancels_idle_worker_and_releases_lock(self):
        state = self.plugin.OwnerQueue(7, NS(), NS())
        self.plugin.queues[7] = state
        maintenance.begin_work(('copy', 7))
        worker = asyncio.create_task(self.plugin._worker(state))
        await asyncio.sleep(0)
        self.assertTrue(maintenance.request_cancel(('copy', 7)))
        await asyncio.wait_for(worker, 2)
        self.assertNotIn(7, self.plugin.queues)
        self.assertFalse(maintenance.is_working(('copy', 7)))
        self.assertIn('Queue cancelled', self.app.send_message.await_args.args[1])

    async def test_unexpected_worker_stop_is_not_reported_as_success(self):
        state = self.plugin.OwnerQueue(7, NS(), NS())
        self.plugin.queues[7] = state
        maintenance.begin_work(('copy', 7))
        worker = asyncio.create_task(self.plugin._worker(state))
        await asyncio.sleep(0)
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
        self.assertIn('stopped unexpectedly', self.app.send_message.await_args.args[1])
        self.assertFalse(maintenance.is_working(('copy', 7)))


if __name__ == '__main__':
    unittest.main()
