"""Verify the media associated with one source post before publishing it."""


from itertools import groupby

from pyrogram import enums

from utils import file_scraper as scraper
from utils.link_rewrite import BOT_LINK
from utils.post_copy import CopyError, copy_post, media_type
from utils.queue_caption import _first_bot_link, format_post_link


def _snapshot(items):
    return [(item.id, scraper._fingerprint(item), getattr(item, 'media_group_id', None),
             bool(getattr(item, 'has_protected_content', False))) for item in items]


async def prepare_media(source, post, channel, target, db, cancelled):
    """Read originals in order and append only files tied to the exact request."""
    originals = [item for item in post if media_type(item)]
    anchor, link = _first_bot_link(post)
    if not originals and not link:
        raise CopyError('No media or source FileBot link.')
    account, target_bot = await scraper._validate_target(source, target, db)

    async def reread_originals():
        actual = await scraper._fetch_messages(source, channel, [item.id for item in post])
        if (len(actual) != len(post) or any(
                getattr(getattr(item, 'chat', None), 'id', None) != channel or
                getattr(item, 'empty', False) for item in actual) or
                _snapshot(actual) != _snapshot(post) or _first_bot_link(actual) != (anchor, link)):
            raise CopyError('Source post changed or could not be verified.')

    await reread_originals()
    if any(getattr(item, 'has_protected_content', False) for item in post):
        raise CopyError('Source post does not allow copying.')
    if any(not scraper._fingerprint(item)[1] for item in originals):
        raise CopyError('Source media has no stable identity.')

    async def store_media(items):
        receipts = []

        async def collect(messages):
            receipts.extend(messages)

        for group, parts in groupby(items, key=lambda item: getattr(item, 'media_group_id', None)):
            members = list(parts)
            if group and len(members) > 1:
                await copy_post(source, source, members[0], db, large_sender=source,
                                resolved_album=members, cancelled=cancelled,
                                preprocess=lambda messages: format_post_link(messages, -1, ''),
                                after_send=collect)
            else:
                receipts.extend(await scraper._store(source, db, members, cancelled))
        return receipts

    if link:
        username, payload = BOT_LINK.fullmatch(link).groups()
        bot = await source.get_chat(username)
        if bot.type != enums.ChatType.BOT:
            raise CopyError('Source link does not identify a bot.')
        async with scraper._locks.setdefault((account.id, bot.id), scraper.asyncio.Lock()):
            scraper._check_cancel(cancelled)
            request = await source.send_message(bot.id, f'/start {payload}')
            files = await scraper._wait_for_candidates(source, bot.id, request.id, cancelled)
            scraper._require_request_match(files, request.id, offer_forward=False)
            files = await scraper._confirm_messages(source, bot.id, files)
            if not files or any(getattr(item, 'has_protected_content', False) for item in files):
                raise CopyError('Source bot files are missing or do not allow copying.')
            stored = await store_media(originals)
            stored += await store_media(files)
            latest = await scraper._candidates(source, bot.id, request.id)
            scraper._require_request_match(latest, request.id, offer_forward=False)
            if _snapshot(latest) != _snapshot(files):
                raise CopyError('Source bot files changed during upload.')
    else:
        stored = await store_media(originals)

    if not stored or any(
            getattr(getattr(item, 'chat', None), 'id', None) != db or
            not scraper._fingerprint(item)[1] for item in stored):
        raise CopyError('Missing FileBot DB upload receipt.')
    ids = [item.id for item in stored]
    url = scraper.make_link(target, db, ids)
    checked = await scraper._fetch_messages(source, db, ids)
    if (len(checked) != len(stored) or any(
            getattr(getattr(item, 'chat', None), 'id', None) != db for item in checked)
            or _snapshot(checked) != _snapshot(stored)):
        raise CopyError('FileBot DB contents did not match the upload receipts.')
    await scraper._verify_delivery(source, account.id, target_bot.id, db, url, stored, cancelled, strict=True)
    await reread_originals()
    return (anchor if anchor is not None else 0), url
