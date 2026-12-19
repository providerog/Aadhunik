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


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_exact_file_uses_only_the_replied_media_and_verifies_delivery(self):
        scraper._locks.clear()
        source = target_client()
        exact = item(11, peer=7)
        stored = item(31, peer=-100123, file_id='exact-file')
        source.send_photo = AsyncMock(return_value=stored)
        source.get_messages = AsyncMock(return_value=[stored])
        control = NS(download_media=AsyncMock(return_value='/tmp/exact.jpg'))
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        delivered = item(41, peer=200, file_id='exact-file')
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=[delivered])):
            result = await scraper.convert_links(source, control, 7, [post], 'target_bot', -100123,
                                                 exact_file=exact)
        self.assertEqual(result[0].text, scraper.make_link('target_bot', -100123, [31]))
        control.download_media.assert_awaited_once()
        self.assertEqual(control.download_media.await_args.args[0].id, exact.id)
        source.send_message.assert_awaited_once()
        self.assertEqual(source.send_message.await_args.args[0], 200)

    async def test_exact_file_from_a_different_user_cannot_be_uploaded(self):
        source = target_client()
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        with patch.object(scraper, '_store', new_callable=AsyncMock) as store:
            with self.assertRaisesRegex(CopyError, 'Reply to one file'):
                await scraper.convert_links(source, NS(), 7, [post], 'target_bot', -100123,
                                            exact_file=item(11, peer=7, sender=8))
        store.assert_not_awaited()
        source.send_message.assert_not_awaited()

    async def test_wrong_target_delivery_blocks_destination_even_when_uploads_match(self):
        scraper._locks.clear()
        source = target_client()
        candidate = item(11, reply=10)
        stored = item(31, peer=-100123, file_id='the-uploaded-file')
        unrelated = item(41, peer=200, file_id='wrong-db-file')
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None, media_group_id=None)
        sender = NS(send_message=AsyncMock())

        async def transform(messages):
            return await scraper.convert_links(source, NS(), 7, messages, 'target_bot', -100123)

        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(side_effect=[[candidate], [unrelated]])), \
             patch.object(scraper, '_candidates', new=AsyncMock(return_value=[candidate])), \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(return_value=[candidate])), \
             patch.object(scraper, '_store', new=AsyncMock(return_value=[stored])):
            with self.assertRaisesRegex(CopyError, 'target FileBot returned different files'):
                await copy_post(source, sender, post, -100999, transform=transform)
        payload = scraper.make_link('target_bot', -100123, [31]).split('?start=')[1]
        source.send_message.assert_awaited_with(200, f'/start {payload}')
        sender.send_message.assert_not_awaited()


class ScraperTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        scraper._locks.clear()
        verifier = patch.object(scraper, '_verify_delivery', new_callable=AsyncMock)
        self.verify_delivery = verifier.start()
        self.addCleanup(verifier.stop)

    async def test_candidates_include_only_incoming_media_from_requested_bot(self):
        values = [item(13), item(12, sender=999), item(9), item(14, peer=999)]
        async def history(*args, **kwargs):
            for value in values:
                yield value
        result = await scraper._candidates(NS(get_chat_history=history), 100, 10)
        self.assertEqual([x.id for x in result], [13])

    async def test_candidates_reject_interleaved_outgoing_and_other_request_replies(self):
        for value in (item(11, outgoing=True), item(12, reply=5)):
            async def history(*args, **kwargs):
                yield value
            with self.subTest(value=value), self.assertRaisesRegex(CopyError, 'source bot|another request'):
                await scraper._candidates(NS(get_chat_history=history), 100, 10)

    async def test_wait_collects_late_files_until_quiet_and_never_returns_a_changing_batch(self):
        a, b = item(11), item(12)
        snapshots = [[a], [a], [a, b]] + [[a, b]] * scraper.QUIET_POLLS
        with patch.object(scraper.asyncio, 'sleep', new=AsyncMock()), \
             patch.object(scraper, '_candidates', new=AsyncMock(side_effect=snapshots)):
            result = await scraper._wait_for_candidates(NS(), 100, 10)
        self.assertEqual([value.id for value in result], [11, 12])
        changing = [[item(mid) for mid in range(11, 12 + index)] for index in range(scraper.MAX_POLLS)]
        with patch.object(scraper.asyncio, 'sleep', new=AsyncMock()), \
             patch.object(scraper, '_candidates', new=AsyncMock(side_effect=changing)):
            with self.assertRaisesRegex(CopyError, 'still arriving'):
                await scraper._wait_for_candidates(NS(), 100, 10)
        with patch.object(scraper.asyncio, 'sleep', new=AsyncMock()), \
             patch.object(scraper, '_candidates', new=AsyncMock(return_value=[])):
            with self.assertRaisesRegex(CopyError, 'No media received'):
                await scraper._wait_for_candidates(NS(), 100, 10)

    async def test_candidate_history_can_include_more_than_one_hundred_files(self):
        values = [item(mid, reply=10) for mid in range(11, 216)]
        async def history(peer, **kwargs):
            self.assertEqual((peer, kwargs['limit'], kwargs['min_id']), (100, 0, 10))
            for value in reversed(values):
                yield value
        result = await scraper._candidates(NS(get_chat_history=history), 100, 10)
        self.assertEqual([value.id for value in result], list(range(11, 216)))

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

    async def test_recheck_uses_telegram_batches_and_detects_a_missing_later_file(self):
        selected = [item(mid) for mid in range(1, 206)]
        async def get_messages(peer, ids, **kwargs):
            return [item(mid) for mid in ids if mid != 205]
        source = NS(get_messages=AsyncMock(side_effect=get_messages))
        with self.assertRaisesRegex(CopyError, 'changed or disappeared'):
            await scraper._confirm_messages(source, 100, selected)
        self.assertEqual([len(call.args[1]) for call in source.get_messages.await_args_list], [200, 5])

    async def test_target_admin_required(self):
        source = target_client()
        source.get_chat_member.return_value = NS(status=enums.ChatMemberStatus.MEMBER)
        with self.assertRaisesRegex(CopyError, 'both be admins'):
            await scraper._validate_target(source, 'target_bot', -100123)

    async def test_album_siblings_follow_directly_linked_item(self):
        source = target_client()
        anchor, sibling = item(11, reply=10), item(12)
        anchor.media_group_id = sibling.media_group_id = 'album-a'
        candidates = [anchor, sibling]
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_store', new=AsyncMock(return_value=[item(31), item(32)])) as store:
            result = await scraper.convert_links(source, NS(), 7, [post], 'target_bot', -100123)
        self.assertEqual(store.await_args.args[2], candidates)
        self.assertEqual(result[0].text, scraper.make_link('target_bot', -100123, [31, 32]))

    async def test_unanchored_album_and_other_request_never_authorize_files(self):
        anchor, other = item(11, reply=10), item(12)
        anchor.media_group_id, other.media_group_id = 'album-a', 'album-b'
        with self.assertRaisesRegex(CopyError, 'files=2, direct=1, grouped=2, anchored_albums=1, unverified=1'):
            scraper._require_request_match([anchor, other], 10)
        other.media_group_id, other.reply_to_message_id = 'album-a', 5
        with self.assertRaisesRegex(CopyError, 'unverified=1'):
            scraper._require_request_match([anchor, other], 10)

    async def test_unlinked_origin_diagnostic_only_reports_counts(self):
        plain, forwarded, hidden = item(11), item(12), item(13)
        forwarded.forward_origin = NS(type=enums.MessageOriginType.CHANNEL,
                                      chat=NS(id=-100555888777), message_id=987654321)
        hidden.forward_origin = NS(type=enums.MessageOriginType.HIDDEN_USER)
        with self.assertRaises(CopyError) as raised:
            scraper._require_request_match([plain, forwarded, hidden], 10)
        diagnostic = str(raised.exception)
        self.assertIn('unverified=3, forwarded=2, channel_origin=1', diagnostic)
        self.assertNotIn('-100555888777', diagnostic)
        self.assertNotIn('987654321', diagnostic)
        self.assertNotIn('f12', diagnostic)

    async def test_source_recheck_rejects_changed_album_provenance(self):
        selected, changed = item(11, reply=10), item(11, reply=10)
        selected.media_group_id, changed.media_group_id = 'album-a', 'album-b'
        source = NS(get_messages=AsyncMock(return_value=[changed]))
        with self.assertRaisesRegex(CopyError, 'changed or disappeared'):
            await scraper._confirm_messages(source, 100, [selected])

    async def test_late_unlinked_media_blocks_upload_without_confirmation(self):
        source = target_client()
        candidates = [item(11, reply=10), item(12)]
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        control = NS(send_message=AsyncMock(), send_photo=AsyncMock())
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_store', new=AsyncMock()) as store:
            with self.assertRaisesRegex(CopyError, 'did not link every file'):
                await scraper.convert_links(source, control, 7, [post], 'target_bot', -100123)
        store.assert_not_awaited()
        control.send_message.assert_not_awaited()
        control.send_photo.assert_not_awaited()

    async def test_many_correlated_files_are_automatically_selected(self):
        source = target_client()
        candidates = [item(mid, reply=10) for mid in range(11, 56)]
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_store', new=AsyncMock(return_value=[item(mid) for mid in range(31, 76)])) as store:
            await scraper.convert_links(source, NS(), 7, [post], 'target_bot', -100123)
        self.assertEqual(store.await_args.args[2], candidates)

    async def test_explicit_strict_policy_rejects_unattributed_replies(self):
        source = target_client()
        candidates = [item(11)]
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_store', new=AsyncMock()) as store:
            with self.assertRaisesRegex(CopyError, 'did not link every file'):
                await scraper.convert_links(source, NS(), 7, [post], 'target_bot', -100123, on_ambiguous='error')
        store.assert_not_awaited()

    async def test_copy_automatically_stores_all_source_files_and_rewrites(self):
        source = target_client()
        candidates = [item(11, reply=10), item(12, reply=10)]
        stored = [item(31, peer=-100123), item(32, peer=-100123)]
        async def get_messages(peer, ids, **kwargs):
            available = stored if peer == -100123 else candidates
            return [value for value in available if value.id in ids]
        source.get_messages = AsyncMock(side_effect=get_messages)
        source.send_photo = AsyncMock(side_effect=stored)
        async def download(message, file_name):
            with open(file_name, 'wb') as file:
                file.write(b'synthetic')
            return file_name
        source.download_media = download
        control = NS(send_message=AsyncMock(), send_photo=AsyncMock())
        sender = NS(send_message=AsyncMock())
        old = 'https://t.me/source_bot?start=abc'
        post = NS(id=55, text=old, entities=None, media_group_id=None)
        async def transform(messages):
            return await scraper.convert_links(source, control, 7, messages, 'target_bot', -100123)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_candidates', new=AsyncMock(return_value=candidates)):
            self.assertEqual(await copy_post(source, sender, post, -100999, transform=transform), {55})
        self.assertEqual(source.send_photo.await_count, 2)
        sender.send_message.assert_awaited_once()
        control.send_message.assert_not_awaited()
        self.assertEqual(sender.send_message.await_args.args[1], scraper.make_link('target_bot', -100123, [31, 32]))
        self.assertEqual(post.text, old)

    async def test_interleaved_db_posts_never_publish_destination(self):
        source = target_client()
        candidates = [item(11, reply=10), item(12, reply=10)]
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None, media_group_id=None)
        sender = NS(send_message=AsyncMock())
        async def transform(messages):
            return await scraper.convert_links(source, NS(), 7, messages, 'target_bot', -100123)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_store', new=AsyncMock(return_value=[item(31), item(33)])):
            with self.assertRaisesRegex(CopyError, 'Other messages'):
                await copy_post(source, sender, post, -100999, transform=transform)
        sender.send_message.assert_not_awaited()

    async def test_files_arriving_during_upload_are_added_before_link_creation(self):
        source = target_client()
        first, later = item(11, reply=10), item(12, reply=10)
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(side_effect=[[first], [first, later]])), \
             patch.object(scraper, '_candidates', new=AsyncMock(side_effect=[[first, later], [first, later]])), \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(side_effect=lambda s, p, items: items)), \
             patch.object(scraper, '_store', new=AsyncMock(side_effect=[[item(31)], [item(32)]])) as store:
            result = await scraper.convert_links(source, NS(), 7, [post], 'target_bot', -100123)
        self.assertEqual([call.args[2] for call in store.await_args_list], [[first], [later]])
        self.assertEqual(result[0].text, scraper.make_link('target_bot', -100123, [31, 32]))

    async def test_unlinked_media_arriving_during_upload_blocks_publication(self):
        source = target_client()
        first = item(11, reply=10)
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None, media_group_id=None)
        sender = NS(send_message=AsyncMock())

        async def transform(messages):
            return await scraper.convert_links(source, NS(), 7, messages, 'target_bot', -100123)

        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=[first])), \
             patch.object(scraper, '_candidates', new=AsyncMock(return_value=[first, item(12)])), \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(return_value=[first])), \
             patch.object(scraper, '_store', new=AsyncMock(return_value=[item(31)])) as store:
            with self.assertRaisesRegex(CopyError, 'did not link every file'):
                await copy_post(source, sender, post, -100999, transform=transform)
        store.assert_awaited_once()
        sender.send_message.assert_not_awaited()

    async def test_changed_source_after_upload_does_not_publish(self):
        source = target_client()
        candidate = item(11, reply=10)
        changed = item(11, reply=10, file_id='changed')
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None, media_group_id=None)
        sender = NS(send_message=AsyncMock())
        async def transform(messages):
            return await scraper.convert_links(source, NS(), 7, messages, 'target_bot', -100123)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=[candidate])), \
             patch.object(scraper, '_candidates', new=AsyncMock(return_value=[changed])), \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(return_value=[candidate])), \
             patch.object(scraper, '_store', new=AsyncMock(return_value=[item(31)])):
            with self.assertRaisesRegex(CopyError, 'changed during upload'):
                await copy_post(source, sender, post, -100999, transform=transform)
        sender.send_message.assert_not_awaited()

    async def test_late_file_disappearing_before_retry_does_not_publish(self):
        source = target_client()
        first, later = item(11, reply=10), item(12, reply=10)
        post = NS(id=55, text='https://t.me/source_bot?start=abc', entities=None, media_group_id=None)
        sender = NS(send_message=AsyncMock())
        async def transform(messages):
            return await scraper.convert_links(source, NS(), 7, messages, 'target_bot', -100123)
        with patch.object(scraper, '_wait_for_candidates', new=AsyncMock(side_effect=[[first], [first]])), \
             patch.object(scraper, '_candidates', new=AsyncMock(return_value=[first, later])), \
             patch.object(scraper, '_confirm_messages', new=AsyncMock(side_effect=lambda s, p, items: items)), \
             patch.object(scraper, '_store', new=AsyncMock(return_value=[item(31)])) as store:
            with self.assertRaisesRegex(CopyError, 'changed during upload'):
                await copy_post(source, sender, post, -100999, transform=transform)
        store.assert_awaited_once()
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
                 patch.object(scraper, '_candidates', new=AsyncMock(side_effect=lambda s, p, i: [item(i + 1, reply=i)])), \
                 patch.object(scraper, '_confirm_messages', new=confirmed), \
                 patch.object(scraper, '_store', new=AsyncMock(side_effect=[[item(31)], [item(32)]])):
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
                    self.assertEqual([value.id for value in await scraper._store(source, channel, [item(11)])], [31])
                source.send_photo.assert_awaited_once()
                self.assertEqual(source.send_photo.await_args.args[0], channel)
                source.get_messages.assert_awaited_once_with(channel, [31], replies=0)

    async def test_store_verifies_large_file_sets_in_batches(self):
        saved = {}
        async def download(*args):
            return '/tmp/synthetic-file', None
        async def upload(channel, path, **kwargs):
            saved[len(saved) + 1] = item(len(saved) + 1, peer=channel)
            return saved[len(saved)]
        async def get_messages(channel, ids, **kwargs):
            return [saved[mid] for mid in ids]
        source = NS(send_photo=AsyncMock(side_effect=upload), get_messages=AsyncMock(side_effect=get_messages))
        with patch.object(scraper, '_download', new=download):
            ids = await scraper._store(source, -100123, [item(mid) for mid in range(1, 206)])
        self.assertEqual([value.id for value in ids], list(range(1, 206)))
        self.assertEqual([len(call.args[1]) for call in source.get_messages.await_args_list], [200, 5])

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
             patch.object(scraper, '_wait_for_candidates', new=AsyncMock(return_value=candidates)), \
             patch.object(scraper, '_candidates', new=AsyncMock(return_value=candidates)):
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
