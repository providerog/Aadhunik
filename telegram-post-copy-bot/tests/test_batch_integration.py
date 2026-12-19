import asyncio
import importlib.util
import sys
import types
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from pyrogram import enums, filters
from test_file_scraper import item as file_item
from test_post_copy import Source, message, media
from utils import file_scraper, maintenance


def load_batch():
    app = NS(on_message=lambda *args, **kwargs: lambda function: function)
    stub_config = NS(API_ID=1, API_HASH='hash', LOG_GROUP=0, STRING=None, FORCE_SUB=0,
                     FREEMIUM_LIMIT=10, PREMIUM_LIMIT=100, ENABLE_PREMIUM=False)
    stub_utils = NS(get_user_data=AsyncMock(), save_user_data=AsyncMock(), get_user_data_key=AsyncMock(),
                    is_premium_user=AsyncMock(return_value=False), E=lambda value: (-10055, 10, 'private'))
    stub_encrypt = NS(dcs=lambda value: 'decoded', ecs=lambda value: 'encrypted')
    modules = {'config': stub_config, 'utils.func': stub_utils, 'shared_client': NS(app=app),
               'plugins.start': NS(subscribe=AsyncMock()),
               'utils.custom_filters': NS(login_in_progress=filters.all), 'utils.encrypt': stub_encrypt}
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('batch_under_test', 'plugins/batch.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def configure_batch_test(batch, sender, source):
    source.get_chat = AsyncMock(return_value=NS(id=-10055, type=enums.ChatType.CHANNEL))
    source.get_me = AsyncMock(return_value=NS(id=7))
    sender.get_me = AsyncMock(return_value=NS(id=8))
    batch.get_uclient = AsyncMock(return_value=source)
    batch.UB[3] = sender
    batch.get_ubot = AsyncMock(return_value=sender)

    async def setting(owner, key, default=None):
        return '-100999' if key == 'chat_id' else {'active': 'target_bot', 'bots': {'target_bot': -100777}}

    batch.get_user_data_key = AsyncMock(side_effect=setting)
    posts, runs = {}, {}

    class Store:
        def __init__(self, *args):
            self.scope = args

        def key(self, item):
            return getattr(item, 'media_group_id', None) or item.id

        async def previous(self, key):
            return posts.get(key)

        async def claim(self, key, source_ids):
            assert key not in posts
            posts[key] = {'state': 'sending'}

        async def published(self, key, ids, link, scope):
            posts[key] = {'state': 'published', 'destination_ids': ids, 'link': link, 'scope': scope}

    async def save(owner, run):
        runs[owner] = run

    batch.batch_progress = NS(Progress=Store, approved=AsyncMock(return_value=True),
                              save_run=AsyncMock(side_effect=save), save_result=AsyncMock())
    batch.prepare_media = AsyncMock(return_value=(0, 'https://t.me/target_bot?start=abc'))
    return posts, runs


class BatchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.batch = load_batch()

    async def test_single_passes_the_replied_file_and_keeps_the_original_post(self):
        bot, source, status = NS(), NS(), NS(edit=AsyncMock())
        exact_file = file_item(11, peer=3)
        post = message(photo=media())
        request = NS(text='https://t.me/c/55/10', chat=NS(id=3), from_user=NS(id=3),
                     reply_to_message=exact_file, reply_text=AsyncMock(return_value=status))
        self.batch.Z[3] = {'step': 'start_single'}
        self.batch.UB[3] = bot
        self.batch.get_ubot = AsyncMock(return_value=bot)
        self.batch.get_uclient = AsyncMock(return_value=source)
        self.batch.get_msg = AsyncMock(return_value=post)
        self.batch.process_msg = AsyncMock(return_value='Copied.')
        await self.batch.text_handler(None, request)
        self.batch.process_msg.assert_awaited_once_with(bot, source, post, '3', 'private', 3, -10055,
                                                       exact_file=exact_file)
        status.edit.assert_awaited_once_with('1/1: Copied.')

    async def test_source_access_failure_and_peer_cache_refresh(self):
        source = NS(get_messages=AsyncMock(side_effect=[RuntimeError('unknown peer'), NS(id=10, empty=False)]))
        async def dialogs():
            yield None
        source.get_dialogs = dialogs
        result = await self.batch.get_msg(None, source, '-10055', 10, 'private')
        self.assertEqual(result.id, 10)
        source.get_messages = AsyncMock(side_effect=RuntimeError('no access'))
        self.assertIsNone(await self.batch.get_msg(None, source, '-10055', 10, 'private'))

    async def test_process_message_uses_setting_and_reports_upload_failure(self):
        self.batch.get_user_data_key = AsyncMock(return_value='-100123/42')
        self.batch.copy_post = AsyncMock(side_effect=RuntimeError('private details'))
        result = await self.batch.process_msg(NS(), NS(), NS(), '3', 'private', 3, -10055)
        self.assertIn('Error copying post (RuntimeError)', result)
        self.assertNotIn('private details', result)
        self.assertEqual(self.batch.copy_post.await_args.args[3:5], (-100123, 42))

    async def test_premium_upload_account_is_not_used_as_private_source(self):
        self.batch.Y = NS()
        self.batch.get_user_data = AsyncMock(return_value={})
        self.assertIsNone(await self.batch.get_uclient(3))

    async def test_queue_does_not_publish_bot_link_without_target_setting(self):
        async def get_setting(uid, key, default=None):
            return '-100123' if key == 'chat_id' else None
        self.batch.get_user_data_key = AsyncMock(side_effect=get_setting)
        post = NS(id=1, text='https://t.me/source_bot?start=abc', entities=None, media_group_id=None)
        sender = NS(send_message=AsyncMock())
        result = await self.batch.process_msg(sender, NS(), post, '3', 'private', 3, -10055,
                                              on_ambiguous='error')
        self.assertIn('/filebot add', result)
        sender.send_message.assert_not_awaited()

    async def test_queue_uses_auto_policy_and_never_publishes_a_conflicting_response(self):
        async def get_setting(uid, key, default=None):
            return '-100123' if key == 'chat_id' else {'active':'target_bot','bots':{'target_bot':-100777}}
        self.batch.get_user_data_key = AsyncMock(side_effect=get_setting)
        self.batch.convert_links = AsyncMock(side_effect=self.batch.CopyError('Conflicting source request.'))
        post = NS(id=1, text='https://t.me/source_bot?start=abc', entities=None, media_group_id=None)
        sender = NS(send_message=AsyncMock())
        result = await self.batch.process_msg(sender, NS(), post, '3', 'private', 3, -10055,
                                              on_ambiguous='auto')
        self.assertIn('Conflicting source request', result)
        self.assertEqual(self.batch.convert_links.await_args.kwargs['on_ambiguous'], 'auto')
        sender.send_message.assert_not_awaited()

    async def test_queue_routes_scraped_files_and_final_posts_to_separate_channels(self):
        media_db, post_channel = -100111, -100222
        candidate = file_item(11, reply=10)
        stored = file_item(31, peer=media_db, file_id='stored-media')
        account = NS(id=7, is_bot=False)
        admin = NS(status=enums.ChatMemberStatus.ADMINISTRATOR, privileges=NS(can_post_messages=True))

        async def get_chat(name):
            if name == 'target_bot':
                return NS(id=200, type=enums.ChatType.BOT)
            if name == media_db:
                return NS(id=media_db, type=enums.ChatType.CHANNEL)
            return NS(id=100, type=enums.ChatType.BOT)

        async def get_messages(peer, ids, **kwargs):
            return [candidate] if peer == 100 else [stored] if peer == media_db else []

        source = NS(get_me=AsyncMock(return_value=account), get_chat=AsyncMock(side_effect=get_chat),
                    get_chat_member=AsyncMock(return_value=admin), send_message=AsyncMock(return_value=NS(id=10)),
                    send_photo=AsyncMock(return_value=stored), get_messages=AsyncMock(side_effect=get_messages))
        sender = NS(send_photo=AsyncMock())
        post = message(photo=media())
        post.caption = 'https://t.me/source_bot?start=abc'
        async def get_setting(uid, key, default=None):
            return str(post_channel) if key == 'chat_id' else {'active': 'target_bot', 'bots': {'target_bot': media_db}}
        async def download(*args):
            return '/tmp/synthetic-file', None
        self.batch.get_user_data_key = AsyncMock(side_effect=get_setting)
        delivered = file_item(32, peer=200, file_id=stored.photo.file_unique_id)
        with patch.object(file_scraper, '_download', new=download), \
             patch.object(file_scraper, '_wait_for_candidates', new=AsyncMock(side_effect=[[candidate], [delivered]])), \
             patch.object(file_scraper, '_candidates', new=AsyncMock(return_value=[candidate])):
            result = await self.batch.process_msg(sender, source, post, '3', 'private', 3, -10055,
                                                  post_source=Source(), on_ambiguous='error', queue_format=True)
        self.assertEqual(result, 'Copied.')
        source.send_photo.assert_awaited_once()
        self.assertEqual(source.send_photo.await_args.args[0], media_db)
        source.get_messages.assert_any_await(media_db, [31], replies=0)
        sender.send_photo.assert_awaited_once()
        self.assertEqual(sender.send_photo.await_args.args[0], post_channel)
        self.assertIn(file_scraper.make_link('target_bot', media_db, [31]), sender.send_photo.await_args.kwargs['caption'])

    async def test_queued_received_media_uses_control_bot_to_download(self):
        async def get_setting(uid, key, default=None):
            return '-100123' if key == 'chat_id' else {'active': 'target_bot', 'bots': {'target_bot': -100777}}
        self.batch.get_user_data_key = AsyncMock(side_effect=get_setting)
        received = message(1, photo=media())
        received.caption = 'https://t.me/target_bot?start=abc'
        control_source, sender = Source(), NS(send_photo=AsyncMock())
        result = await self.batch.process_msg(sender, NS(), received, '3', 'private', 3, 3,
                                              post_source=control_source, on_ambiguous='error')
        self.assertEqual(result, 'Copied.')
        self.assertTrue(control_source.paths)
        sender.send_photo.assert_awaited_once()

    async def test_legacy_session_is_migrated_after_login(self):
        self.batch.get_user_data = AsyncMock(return_value={'session_string': 'legacy-session'})
        self.batch.dcs = Mock(side_effect=ValueError())
        self.batch.ecs = Mock(return_value='encrypted')
        client = NS(start=AsyncMock())
        self.batch.Client = Mock(return_value=client)
        result = await self.batch.get_uclient(3)
        self.assertIs(result, client)
        self.batch.save_user_data.assert_awaited_once_with(3, 'session_string', 'encrypted')
        self.assertTrue(self.batch.Client.call_args.kwargs['in_memory'])

    async def test_batch_copies_early_album_once_without_invalid_ids(self):
        batch = self.batch
        uid = 3
        posts = [message(id, photo=media()) for id in range(5, 10)]
        for post in posts:
            post.media_group_id = 'album'
        posts[0].caption = 'original album without a bot link'
        source = Source(group=posts)
        source.get_messages = AsyncMock(wraps=source.get_messages)
        sender = NS(send_media_group=AsyncMock())
        batch.Z[uid] = {'step': 'count', 'cid': -10055, 'sid': 5, 'lt': 'private'}
        batch.UB[uid] = sender
        batch.get_ubot = AsyncMock(return_value=sender)
        batch.get_uclient = AsyncMock(return_value=source)
        batch.get_msg = AsyncMock(side_effect=lambda c, u, i, mid, lt: posts[mid - 5])
        async def get_setting(uid, key, default=None):
            return '-100123' if key == 'chat_id' else {'active': 'target_bot', 'bots': {'target_bot': -100777}}
        batch.get_user_data_key = AsyncMock(side_effect=get_setting)
        configure_batch_test(batch, sender, source)
        sender.send_media_group.return_value = [NS(id=mid, chat=NS(id=-100999)) for mid in range(30, 35)]
        status = NS(id=99, edit=AsyncMock())
        msg = NS(from_user=NS(id=uid), chat=NS(id=uid), text='5', reply_text=AsyncMock(return_value=status))
        with patch.object(batch.asyncio, 'sleep', new=AsyncMock()):
            await batch.text_handler(NS(), msg)
        source.get_messages.assert_awaited_once()
        self.assertEqual(source.requested_ids, list(range(1, 15)))
        sender.send_media_group.assert_awaited_once()
        album = sender.send_media_group.await_args.args[1]
        self.assertEqual(album[0].caption, 'Here is your link🖇️:\n\nhttps://t.me/target_bot?start=abc')
        self.assertTrue(all(not item.caption for item in album[1:]))
        self.assertIn('1 published', msg.reply_text.await_args.args[0])

    async def test_update_waits_for_active_batch(self):
        batch = self.batch
        uid = 3
        batch.Z[uid] = {'step':'count','cid':-10055,'sid':7,'lt':'private'}
        sender = NS()
        batch.UB[uid] = sender
        batch.get_ubot = AsyncMock(return_value=sender)
        configure_batch_test(batch, sender, NS())
        entered, release = asyncio.Event(), asyncio.Event()
        async def get_message(*args):
            entered.set()
            await release.wait()
            return NS(id=7)
        batch.get_msg = AsyncMock(side_effect=get_message)
        batch.process_msg = AsyncMock(return_value='Copied.')
        status=NS(id=99, edit=AsyncMock())
        msg=NS(from_user=NS(id=uid),chat=NS(id=uid),text='1',reply_text=AsyncMock(return_value=status))
        try:
            with patch.object(batch.asyncio,'sleep',new=AsyncMock()):
                task=asyncio.create_task(batch.text_handler(None,msg))
                await asyncio.wait_for(entered.wait(),1)
                self.assertFalse(maintenance.begin_update())
                release.set()
                await task
            self.assertTrue(maintenance.begin_update())
        finally:
            release.set()
            maintenance.end_update()
            maintenance.end_work(('copy',uid))

    async def test_batch_waits_for_automatic_conversion_before_publishing(self):
        batch = self.batch
        uid = 3
        sender = NS(send_message=AsyncMock())
        source = NS()
        post = NS(id=7, text='https://t.me/source_bot?start=abc', entities=None, media_group_id=None)
        batch.Z[uid] = {'step':'count', 'cid':-10055, 'sid':7, 'lt':'private'}
        batch.UB[uid] = sender
        batch.get_ubot = AsyncMock(return_value=sender)
        configure_batch_test(batch, sender, source)
        post.chat = NS(id=-10055)
        batch.get_msg = AsyncMock(return_value=post)
        sender.send_message.return_value = NS(id=35, chat=NS(id=-100999))
        entered, release = asyncio.Event(), asyncio.Event()

        async def prepare(*args):
            entered.set()
            await release.wait()
            return 0, 'https://t.me/target_bot?start=abc'

        batch.prepare_media = AsyncMock(side_effect=prepare)
        status = NS(id=99, edit=AsyncMock())
        message = NS(from_user=NS(id=uid), chat=NS(id=uid), text='1', reply_text=AsyncMock(return_value=status))
        try:
            with patch.object(batch.asyncio, 'sleep', new=AsyncMock()):
                task = asyncio.create_task(batch.text_handler(None, message))
                await asyncio.wait_for(entered.wait(), 1)
                sender.send_message.assert_not_awaited()
                self.assertFalse(maintenance.begin_update())
                release.set()
                await task
            sender.send_message.assert_awaited_once()
            self.assertIn('1 published', message.reply_text.await_args.args[0])
        finally:
            release.set()
            maintenance.end_update()
            maintenance.end_work(('copy',uid))

    async def test_stop_marks_single_copy_cancelled(self):
        batch = self.batch
        self.assertTrue(maintenance.begin_work(('copy', 3)))
        message = NS(from_user=NS(id=3), reply_text=AsyncMock())
        try:
            await batch.cancel_cmd(None, message)
            self.assertTrue(maintenance.is_cancelled(('copy', 3)))
            self.assertIn('Cancellation requested', message.reply_text.await_args.args[0])
        finally:
            maintenance.end_work(('copy', 3))

    async def test_retry_preserves_success_and_blocks_unknown_send(self):
        batch = self.batch
        sender = NS(send_photo=AsyncMock(side_effect=[
            NS(id=30, chat=NS(id=-100999)), TimeoutError()]))
        posts, runs = configure_batch_test(batch, sender, Source())
        uid = 3
        batch.get_msg = AsyncMock(side_effect=lambda *args: message(args[3], photo=media()))
        msg = NS(chat=NS(id=uid), reply_text=AsyncMock())
        state = {'step': 'count', 'cid': -10055, 'sid': 10, 'lt': 'private'}
        batch.Z[uid] = state.copy()
        await batch.run_batch(None, msg, uid, 3)
        self.assertEqual(posts[10]['destination_ids'], [30])
        self.assertEqual(runs[uid]['results']['11']['state'], 'unknown')
        self.assertNotIn('12', runs[uid]['results'])
        batch.Z[uid] = state.copy()
        await batch.run_batch(None, msg, uid, 3, resume=runs[uid])
        self.assertEqual(sender.send_photo.await_count, 2)

    async def test_retry_only_publishes_previously_unmatched_post(self):
        batch = self.batch
        sender = NS(send_photo=AsyncMock(side_effect=[
            NS(id=30, chat=NS(id=-100999)), NS(id=31, chat=NS(id=-100999))]))
        _, runs = configure_batch_test(batch, sender, Source())
        uid = 3
        batch.get_msg = AsyncMock(side_effect=lambda *args: message(args[3], photo=media()))
        link = 'https://t.me/target_bot?start=abc'
        batch.prepare_media.side_effect = [batch.CopyError('Source reply unlinked'), (0, link), (0, link)]
        msg = NS(chat=NS(id=uid), reply_text=AsyncMock())
        state = {'step': 'count', 'cid': -10055, 'sid': 10, 'lt': 'private'}
        batch.Z[uid] = state.copy()
        await batch.run_batch(None, msg, uid, 2)
        self.assertIn('10: failed — Source reply unlinked', msg.reply_text.await_args.args[0])
        batch.Z[uid] = state.copy()
        await batch.run_batch(None, msg, uid, 2, resume=runs[uid])
        self.assertEqual(sender.send_photo.await_count, 2)
        self.assertEqual(runs[uid]['results']['11']['detail'], 'Destination IDs: [30]')
        self.assertEqual(runs[uid]['results']['10']['detail'], 'Destination IDs: [31]')

    async def test_full_batch_requires_trial_approval_before_read_or_send(self):
        batch = self.batch
        sender = NS(send_photo=AsyncMock())
        configure_batch_test(batch, sender, Source())
        batch.batch_progress.approved.return_value = None
        batch.get_msg = AsyncMock()
        batch.Z[3] = {'step': 'count', 'cid': -10055, 'sid': 10, 'lt': 'private'}
        msg = NS(chat=NS(id=3), reply_text=AsyncMock())
        await batch.run_batch(None, msg, 3, 5)
        self.assertIn('Full batch locked', msg.reply_text.await_args.args[0])
        batch.get_msg.assert_not_awaited()
        sender.send_photo.assert_not_awaited()

    async def test_restarted_batch_holds_a_persisted_send_even_before_result_was_saved(self):
        batch = self.batch
        sender = NS(send_photo=AsyncMock())
        posts, _ = configure_batch_test(batch, sender, Source())
        posts[10] = {'state': 'sending'}
        batch.get_msg = AsyncMock(return_value=message(10, photo=media()))
        batch.Z[3] = {'step': 'count', 'cid': -10055, 'sid': 10, 'lt': 'private'}
        msg = NS(chat=NS(id=3), reply_text=AsyncMock())
        await batch.run_batch(None, msg, 3, 1)
        self.assertIn('10: unknown', msg.reply_text.await_args.args[0])
        sender.send_photo.assert_not_awaited()
