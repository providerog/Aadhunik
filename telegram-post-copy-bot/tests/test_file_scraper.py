import asyncio
import base64
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from pyrogram import enums
from pyrogram.errors import ChatWriteForbidden
from utils import file_scraper as scraper, file_selection as selection
from utils.post_copy import CopyError, copy_post


def item(mid, peer=100, *, sender=None, reply=None, outgoing=False, file_id=None):
    return NS(id=mid, chat=NS(id=peer), from_user=NS(id=peer if sender is None else sender),
              outgoing=outgoing, reply_to_message_id=reply, media_group_id=None,
              photo=NS(file_unique_id=file_id or f'file{mid}', file_id=f'f{mid}', file_size=5,
                       file_name=None, thumbs=None), text=None, caption=None, entities=None,
              caption_entities=None, reply_markup=None)


def target_client():
    account = NS(id=7, is_bot=False)
    bot = NS(id=200, type=enums.ChatType.BOT)
    channel = NS(id=-100123, type=enums.ChatType.CHANNEL)
    source_bot = NS(id=100, type=enums.ChatType.BOT)
    admin = NS(status=enums.ChatMemberStatus.ADMINISTRATOR, privileges=NS(can_post_messages=True))
    async def chat(name):
        return channel if name == -100123 else bot if name == 'target_bot' else source_bot
    client = NS(get_me=AsyncMock(return_value=account), get_chat=AsyncMock(side_effect=chat),
                get_chat_member=AsyncMock(return_value=admin), send_message=AsyncMock(return_value=NS(id=10)))
    return client


class ScraperTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scraper._locks.clear()

    async def test_candidates_include_only_incoming_media_from_requested_bot(self):
        values = [item(13), item(12, sender=999), item(11, outgoing=True), item(9), item(14, peer=999)]
        async def history(*args, **kwargs):
            for value in values:
                yield value
        result = await scraper._candidates(NS(get_chat_history=history), 100, 10)
        self.assertEqual([x.id for x in result], [13])

    async def test_paid_media_is_not_silently_skipped(self):
        paid = item(11)
        paid.photo = None
        paid.paid_media = NS()
        async def history(*args, **kwargs):
            yield paid
        with self.assertRaisesRegex(CopyError, 'paid media'):
            await scraper._candidates(NS(get_chat_history=history), 100, 10)

    async def test_recheck_rejects_changed_or_deleted_files(self):
        selected = item(11)
        source = NS(get_messages=AsyncMock(return_value=[item(11, file_id='different')]))
        with self.assertRaisesRegex(CopyError, 'changed or disappeared'):
            await scraper._confirm_messages(source, 100, [selected])
        source.get_messages.return_value = []
        with self.assertRaisesRegex(CopyError, 'changed or disappeared'):
            await scraper._confirm_messages(source, 100, [selected])

    async def test_target_admin_required(self):
        source = target_client()
        source.get_chat_member.return_value = NS(status=enums.ChatMemberStatus.MEMBER)
        with self.assertRaisesRegex(CopyError, 'both be admins'):
            await scraper._validate_target(source, 'target_bot', -100123)

    async def test_ambiguous_replies_wait_for_owner_before_upload(self):
        source = target_client()
        candidates = [item(11), item(12)]
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        entered, release = asyncio.Event(), asyncio.Event()
        async def choose(*args, **kwargs):
            entered.set()
            await release.wait()
            return [candidates[1]]
        store = AsyncMock(return_value=[31])
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, 'choose_media', new=choose), \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(side_effect=lambda s,p,items: items)), \
             patch.object(scraper, '_store', new=store):
            task = asyncio.create_task(scraper.convert_links(source, NS(), 7, [post], 'target_bot', -100123))
            await asyncio.wait_for(entered.wait(), 1)
            store.assert_not_awaited()
            release.set()
            result = await task
        self.assertEqual(store.await_args.args[2], [candidates[1]])
        self.assertEqual(result[0].text, scraper.make_link('target_bot', -100123, [31]))
        self.assertEqual(post.text, 'https://t.me/source_bot?start=abc')

    async def test_correlated_reply_does_not_require_selection(self):
        source = target_client()
        candidates = [item(11, reply=10)]
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, 'choose_media', new=AsyncMock()) as choose, \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_store', new=AsyncMock(return_value=[31])):
            await scraper.convert_links(source, NS(), 7, [post], 'target_bot', -100123)
        choose.assert_not_awaited()

    async def test_queue_rejects_unattributed_replies_without_upload_or_selection(self):
        source = target_client()
        candidates = [item(11)]
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, 'choose_media', new=AsyncMock()) as choose, \
             patch.object(scraper, '_store', new=AsyncMock()) as store:
            with self.assertRaisesRegex(CopyError, 'Queue paused to prevent mixing'):
                await scraper.convert_links(source, NS(), 7, [post], 'target_bot', -100123, on_ambiguous='error')
        choose.assert_not_awaited()
        store.assert_not_awaited()

    async def test_copy_waits_for_selection_then_stores_and_rewrites(self):
        source = target_client()
        candidates = [item(11), item(12)]
        stored = item(31, peer=-100123)
        source.get_messages = AsyncMock(side_effect=lambda peer, ids, **kw: [stored] if peer == -100123 else [candidates[1]])
        source.send_photo = AsyncMock(return_value=stored)
        async def download(message, file_name):
            with open(file_name, 'wb') as file:
                file.write(b'synthetic')
            return file_name
        source.download_media = download
        prompt = NS(edit_reply_markup=AsyncMock())
        control = NS(send_message=AsyncMock(side_effect=[NS(), NS(), prompt]), send_photo=AsyncMock())
        sender = NS(send_message=AsyncMock())
        old = 'https://t.me/source_bot?start=abc'
        post = NS(id=55, text=old, entities=None, media_group_id=None)
        async def transform(messages):
            return await scraper.convert_links(source, control, 7, messages, 'target_bot', -100123)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)):
            task = asyncio.create_task(copy_post(source, sender, post, -100999, transform=transform))
            for _ in range(20):
                if 7 in selection._pending:
                    break
                await asyncio.sleep(0)
            pending = selection._pending[7]
            source.send_photo.assert_not_awaited()
            sender.send_message.assert_not_awaited()
            async def click(action):
                query = NS(from_user=NS(id=7), message=NS(chat=NS(id=7), edit_reply_markup=AsyncMock()),
                           data=f'fs:{pending.nonce}:{action}', answer=AsyncMock())
                await selection.selection_callback(query)
            await click('t:12')
            await click('d')
            self.assertEqual(await task, {55})
        source.send_photo.assert_awaited_once()
        sender.send_message.assert_awaited_once()
        self.assertEqual(sender.send_message.await_args.args[1], scraper.make_link('target_bot', -100123, [31]))
        self.assertEqual(post.text, old)

    async def test_interleaved_db_posts_never_publish_destination(self):
        source = target_client()
        candidates = [item(11, reply=10), item(12, reply=10)]
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None, media_group_id=None)
        sender = NS(send_message=AsyncMock())
        async def transform(messages):
            return await scraper.convert_links(source, NS(), 7, messages, 'target_bot', -100123)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_store', new=AsyncMock(return_value=[31, 33])):
            with self.assertRaisesRegex(CopyError, 'Other messages'):
                await copy_post(source, sender, post, -100999, transform=transform)
        sender.send_message.assert_not_awaited()

    async def test_concurrent_requests_to_same_source_bot_are_serialized(self):
        source = target_client()
        source.send_message.side_effect = [NS(id=10), NS(id=20)]
        first_started, release = asyncio.Event(), asyncio.Event()
        async def wait(source, peer_id, start_id, cancelled=None):
            if start_id == 10:
                first_started.set()
                await release.wait()
            return [item(start_id + 1, reply=start_id)]
        posts = [NS(id=55, text='https://t.me/source_bot?start=a', entities=None),
                 NS(id=56, text='https://t.me/source_bot?start=b', entities=None)]
        async def confirmed(source, peer_id, items):
            return items
        try:
            with patch.object(scraper, '_wait_for_candidates', new=wait), \
                 patch.object(scraper, '_confirm_messages', new=confirmed), \
                 patch.object(scraper, '_store', new=AsyncMock(side_effect=[[31], [32]])):
                first = asyncio.create_task(scraper.convert_links(source, NS(), 7, [posts[0]], 'target_bot', -100123))
                await asyncio.wait_for(first_started.wait(), 1)
                second = asyncio.create_task(scraper.convert_links(source, NS(), 7, [posts[1]], 'target_bot', -100123))
                for _ in range(5):
                    await asyncio.sleep(0)
                self.assertEqual(source.send_message.await_count, 1)
                release.set()
                await asyncio.gather(first, second)
            self.assertEqual(source.send_message.await_count, 2)
        finally:
            release.set()

    async def test_storage_upload_failure_is_reported(self):
        source = NS(send_photo=AsyncMock(side_effect=ChatWriteForbidden()))
        async def download(*args):
            return '/tmp/synthetic-file', None
        with patch.object(scraper, '_download', new=download):
            with self.assertRaisesRegex(CopyError, 'Target DB upload failed'):
                await scraper._store(source, -100123, [item(11)])

    async def test_store_rechecks_each_file_in_its_assigned_channel(self):
        async def download(*args):
            return '/tmp/synthetic-file', None

        for channel in (-100123, -100456):
            with self.subTest(channel=channel):
                stored = item(31, peer=channel, file_id=f'db-{channel}')
                source = NS(send_photo=AsyncMock(return_value=stored),
                            get_messages=AsyncMock(return_value=[stored]))
                with patch.object(scraper, '_download', new=download):
                    self.assertEqual(await scraper._store(source, channel, [item(11)]), [31])
                source.send_photo.assert_awaited_once()
                self.assertEqual(source.send_photo.await_args.args[0], channel)
                source.get_messages.assert_awaited_once_with(channel, [31], replies=0)

    async def test_store_rejects_wrong_channel_missing_or_changed_files(self):
        async def download(*args):
            return '/tmp/synthetic-file', None

        stored = item(31, peer=-100123, file_id='expected')
        cases = [([], 'File not found'),
                 ([item(31, peer=-100456, file_id='expected')], 'File not found'),
                 ([item(31, peer=-100123, file_id='other')], 'File not found')]
        with patch.object(scraper, '_download', new=download):
            for result, error in cases:
                with self.subTest(result=result):
                    source = NS(send_photo=AsyncMock(return_value=stored), get_messages=AsyncMock(return_value=result))
                    with self.assertRaisesRegex(CopyError, error):
                        await scraper._store(source, -100123, [item(11)])
            source = NS(send_photo=AsyncMock(return_value=item(31, peer=-100456)), get_messages=AsyncMock())
            with self.assertRaisesRegex(CopyError, 'did not confirm'):
                await scraper._store(source, -100123, [item(11)])
            source.get_messages.assert_not_awaited()
            source = NS(send_photo=AsyncMock(return_value=stored),
                        get_messages=AsyncMock(side_effect=ChatWriteForbidden()))
            with self.assertRaisesRegex(CopyError, 'Cannot verify files.*Some uploaded files'):
                await scraper._store(source, -100123, [item(11)])

    async def test_two_target_bots_store_and_link_only_their_own_channel(self):
        channels = {'first_bot': -100123, 'second_bot': -100456}
        target_ids = {'first_bot': 200, 'second_bot': 201}
        saved = {}
        candidates = [item(11, reply=10)]
        account = NS(id=7, is_bot=False)
        admin = NS(status=enums.ChatMemberStatus.ADMINISTRATOR, privileges=NS(can_post_messages=True))

        async def get_chat(name):
            if name in channels:
                return NS(id=target_ids[name], type=enums.ChatType.BOT)
            if name in channels.values():
                return NS(id=name, type=enums.ChatType.CHANNEL)
            return NS(id=100, type=enums.ChatType.BOT)

        async def upload(channel, path, **kwargs):
            result = item(31, peer=channel, file_id=f'only-{channel}')
            saved[(channel, result.id)] = result
            return result

        async def get_messages(peer, ids, **kwargs):
            if peer == 100:
                return candidates
            return [saved[(peer, mid)] for mid in ids if (peer, mid) in saved]

        async def download(*args):
            return '/tmp/synthetic-file', None

        source = NS(get_me=AsyncMock(return_value=account), get_chat=AsyncMock(side_effect=get_chat),
                    get_chat_member=AsyncMock(return_value=admin), send_message=AsyncMock(return_value=NS(id=10)),
                    send_photo=AsyncMock(side_effect=upload), get_messages=AsyncMock(side_effect=get_messages))
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        with patch.object(scraper, '_download', new=download), \
             patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)):
            first, second = await asyncio.gather(*(
                scraper.convert_links(source, NS(), 7, [post], username, channel)
                for username, channel in channels.items()
            ))
        self.assertEqual(first[0].text, scraper.make_link('first_bot', -100123, [31]))
        self.assertEqual(second[0].text, scraper.make_link('second_bot', -100456, [31]))
        self.assertNotEqual(scraper._fingerprint(saved[(-100123, 31)]),
                            scraper._fingerprint(saved[(-100456, 31)]))
        self.assertEqual({call.args[0] for call in source.send_photo.await_args_list}, set(channels.values()))

    async def test_cancellation_after_download_prevents_upload(self):
        source = NS(send_photo=AsyncMock())
        state = {'cancelled': False}
        async def download(*args):
            state['cancelled'] = True
            return '/tmp/synthetic-file', None
        with patch.object(scraper, '_download', new=download):
            with self.assertRaisesRegex(CopyError, 'cancelled'):
                await scraper._store(source, -100123, [item(11)], lambda: state['cancelled'])
        source.send_photo.assert_not_awaited()

    def test_generated_payload_and_interleaved_db_ids(self):
        url = scraper.make_link('target_bot', -100123, [8, 9])
        encoded = url.split('=')[1]
        payload = base64.urlsafe_b64decode(encoded + '=' * (-len(encoded) % 4)).decode()
        self.assertEqual(payload, f'get-{8 * 100123}-{9 * 100123}')
        with self.assertRaisesRegex(CopyError, 'Other messages'):
            scraper.make_link('target_bot', -100123, [8, 10])


class SelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_confirms_only_selected_media_and_other_owner_cannot(self):
        owner = 7
        items = [item(11), item(12)]
        prompt = NS(edit_reply_markup=AsyncMock())
        control = NS(send_message=AsyncMock(side_effect=[NS(), NS(), prompt]), send_photo=AsyncMock())
        task = asyncio.create_task(selection.choose_media(control, owner, NS(), items, AsyncMock(return_value=items)))
        await asyncio.sleep(0)
        pending = selection._pending[owner]
        async def click(user, action, suffix=''):
            query = NS(from_user=NS(id=user), message=NS(chat=NS(id=user), edit_reply_markup=AsyncMock()),
                       data=f'fs:{pending.nonce}:{action}{suffix}', answer=AsyncMock())
            await selection.selection_callback(query)
            return query
        unauthorized = await click(8, 't', ':11')
        self.assertIn('unavailable', unauthorized.answer.await_args.args[0])
        empty = await click(owner, 'd')
        self.assertIn('at least one', empty.answer.await_args.args[0])
        self.assertFalse(task.done())
        await click(owner, 't', ':12')
        self.assertFalse(task.done())
        await click(owner, 'd')
        self.assertEqual(await task, [items[1]])
        prompt.edit_reply_markup.assert_awaited_once_with(None)

    async def test_stop_cancels_selection_without_result(self):
        owner = 7
        prompt = NS(edit_reply_markup=AsyncMock())
        control = NS(send_message=AsyncMock(side_effect=[NS(), prompt]), send_photo=AsyncMock())
        task = asyncio.create_task(selection.choose_media(control, owner, NS(), [item(11)], AsyncMock()))
        await asyncio.sleep(0)
        self.assertTrue(selection.cancel_selection(owner))
        with self.assertRaisesRegex(CopyError, 'cancelled'):
            await task
        self.assertNotIn(owner, selection._pending)

    async def test_refresh_appends_files_without_changing_old_numbers(self):
        owner = 7
        first, second = item(11), item(12)
        prompt = NS(edit_reply_markup=AsyncMock())
        control = NS(send_message=AsyncMock(side_effect=[NS(), prompt, NS()]), send_photo=AsyncMock())
        refresh = AsyncMock(return_value=[second])
        task = asyncio.create_task(selection.choose_media(control, owner, NS(), [first], refresh))
        await asyncio.sleep(0)
        pending = selection._pending[owner]
        query = NS(from_user=NS(id=owner), message=NS(chat=NS(id=owner), edit_reply_markup=AsyncMock()),
                   data=f'fs:{pending.nonce}:r', answer=AsyncMock())
        await selection.selection_callback(query)
        self.assertEqual([x.id for x in pending.candidates], [11, 12])
        self.assertIn('2.', control.send_message.await_args.args[1])
        self.assertTrue(selection.cancel_selection(owner))
        with self.assertRaises(CopyError):
            await task


if __name__ == '__main__':
    unittest.main()
