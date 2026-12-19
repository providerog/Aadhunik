"""Retrieve bot-linked media and create Corning-compatible file links.

The /start interaction is adapted from Corning's GPL-3.0 scraper at
providerog/Corning, commit 8f110dc0bf4eb897e1faf7505bd6414f4a909a82.
"""

import asyncio
import base64
from copy import copy
import logging
import tempfile

from pyrogram import enums
from pyrogram.errors import RPCError

from utils.link_rewrite import BOT_LINK, bot_links, rewrite_message
from utils.post_copy import CopyError, _caption, _download, _metadata, check_message, media_type


_locks = {}
logger = logging.getLogger(__name__)
MESSAGE_BATCH_SIZE = 200
POLL_INTERVAL = 2
QUIET_POLLS = 6
MAX_POLLS = 60


async def _validate_target(source, username, channel_id):
    try:
        account = await source.get_me()
        if getattr(account, "is_bot", False):
            raise CopyError("Use /login with a Telegram user account for file-link conversion.")
        bot = await source.get_chat(username)
        channel = await source.get_chat(channel_id)
        if bot.type != enums.ChatType.BOT or channel.type != enums.ChatType.CHANNEL or channel.id != channel_id:
            raise CopyError("Check the target bot username and numeric DB channel ID.")
        account_member = await source.get_chat_member(channel_id, account.id)
        bot_member = await source.get_chat_member(channel_id, bot.id)
        admins = (enums.ChatMemberStatus.OWNER, enums.ChatMemberStatus.ADMINISTRATOR)
        if account_member.status not in admins or bot_member.status not in admins:
            raise CopyError("The /login account and target bot must both be admins of the target DB channel.")
        privileges = getattr(account_member, "privileges", None)
        if account_member.status == enums.ChatMemberStatus.ADMINISTRATOR and privileges and not privileges.can_post_messages:
            raise CopyError("Give the /login account permission to post in the target DB channel.")
        return account, bot
    except CopyError:
        raise
    except RPCError as exc:
        raise CopyError(f"Cannot access the target bot or DB channel ({type(exc).__name__}). Check admin access.") from exc


async def _candidates(source, peer_id, start_id):
    found = []
    try:
        async for item in source.get_chat_history(peer_id, limit=0, min_id=start_id):
            if (getattr(item, "id", 0) > start_id and
                    getattr(getattr(item, "chat", None), "id", None) == peer_id and
                    getattr(item, "outgoing", False)):
                raise CopyError("Another message was sent to the source bot during this request. Retry after the conversation is quiet.")
            if (getattr(item, "id", 0) > start_id and
                    getattr(getattr(item, "chat", None), "id", None) == peer_id and
                    getattr(getattr(item, "from_user", None), "id", None) == peer_id and
                    not getattr(item, "outgoing", False)):
                if getattr(item, "paid_media", None):
                    raise CopyError("Telegram paid media cannot currently be copied faithfully.")
                if media_type(item):
                    reply_to = getattr(item, "reply_to_message_id", None)
                    if (getattr(item, "reply_to_chat_id", None) not in (None, peer_id) or
                            (reply_to is not None and reply_to != start_id)):
                        raise CopyError("A source file is linked to another request. Retry after the conversation is quiet.")
                    found.append(item)
    except RPCError as exc:
        raise CopyError(f"Cannot read source bot replies ({type(exc).__name__}).") from exc
    return sorted(found, key=lambda item: item.id)


def _check_cancel(cancelled):
    if cancelled and cancelled():
        raise CopyError("Copy cancelled.")


async def _wait_for_candidates(source, peer_id, start_id, cancelled=None):
    previous = None
    stable = 0
    for _ in range(MAX_POLLS):
        await asyncio.sleep(POLL_INTERVAL)
        _check_cancel(cancelled)
        items = await _candidates(source, peer_id, start_id)
        ids = tuple(item.id for item in items)
        if ids and ids == previous:
            stable += 1
            if stable >= QUIET_POLLS:
                return items
        else:
            stable = 0
        previous = ids
    if previous:
        raise CopyError("Source files are still arriving. Retry after the source bot finishes sending them.")
    raise CopyError("No media received. Complete any join, verification or premium step in the source bot, then retry.")


def _fingerprint(item):
    kind = media_type(item)
    media = getattr(item, kind, None) if kind else None
    return (kind, getattr(media, "file_unique_id", None) or getattr(media, "file_id", None))


def _provenance(item):
    return (getattr(item, "reply_to_message_id", None), getattr(item, "media_group_id", None),
            getattr(item, "reply_to_chat_id", None))


async def _confirm_messages(source, peer_id, selected):
    try:
        actual = await _fetch_messages(source, peer_id, [item.id for item in selected])
    except RPCError as exc:
        raise CopyError(f"Cannot recheck selected source files ({type(exc).__name__}).") from exc
    by_id = {item.id: item for item in actual if item and not getattr(item, "empty", False)}
    result = []
    for item in selected:
        current = by_id.get(item.id)
        fingerprint = _fingerprint(item)
        if (not current or getattr(getattr(current, "chat", None), "id", None) != peer_id or
                getattr(getattr(current, "from_user", None), "id", None) != peer_id or
                not fingerprint[1] or _fingerprint(current) != fingerprint or
                _provenance(current) != _provenance(item)):
            raise CopyError("A selected source file changed or disappeared. Retry and select again.")
        result.append(current)
    return result


async def _fetch_messages(source, peer_id, message_ids):
    """Retrieve messages in Telegram's maximum-sized batches."""
    result = []
    for start in range(0, len(message_ids), MESSAGE_BATCH_SIZE):
        result.extend(await source.get_messages(peer_id, message_ids[start:start + MESSAGE_BATCH_SIZE], replies=0))
    return result


def make_link(username, channel_id, message_ids):
    if not message_ids or any(not isinstance(mid, int) or mid <= 0 for mid in message_ids):
        raise CopyError("The stored file IDs are invalid.")
    if message_ids != list(range(message_ids[0], message_ids[0] + len(message_ids))):
        raise CopyError("Other messages appeared between stored files. No link was created; uploaded files may remain in the DB channel.")
    first = message_ids[0] * abs(channel_id)
    last = message_ids[-1] * abs(channel_id)
    payload = f"get-{first}" if len(message_ids) == 1 else f"get-{first}-{last}"
    encoded = base64.urlsafe_b64encode(payload.encode()).decode().rstrip("=")
    if len(encoded) > 64:
        raise CopyError("The target link exceeds Telegram's start-parameter limit.")
    return f"https://t.me/{username}?start={encoded}"


async def _store(source, channel_id, selected, cancelled=None, *, download_client=None):
    prepared = []
    for item in selected:
        clean = copy(item)
        # The request is for media; source-bot action buttons are not file content.
        clean.reply_markup = None
        kind = check_message(clean)
        if not kind:
            raise CopyError("The selected item is not supported media.")
        if kind in ("sticker", "video_note") and getattr(clean, "caption", None):
            raise CopyError("This media caption cannot be preserved.")
        prepared.append((clean, kind))
    stored = []
    uploaded = False
    try:
        with tempfile.TemporaryDirectory(prefix="telegram-filebot-") as directory:
            for item, kind in prepared:
                _check_cancel(cancelled)
                path, thumb = await _download(download_client or source, item, kind, directory)
                _check_cancel(cancelled)
                kwargs = _metadata(kind, item, thumb)
                if kind == "document":
                    kwargs["force_document"] = True
                if kind not in ("sticker", "video_note"):
                    kwargs.update(_caption(item))
                if kind in ("photo", "video", "animation"):
                    kwargs["invert_media"] = getattr(item, "invert_media", None)
                result = await getattr(source, "send_" + kind)(channel_id, path, **kwargs)
                uploaded = True
                if (not result or not getattr(result, "id", None) or
                        getattr(getattr(result, "chat", None), "id", None) != channel_id or
                        not _fingerprint(result)[1] or media_type(result) != kind):
                    raise CopyError("The target DB channel did not confirm a stored file.")
                stored.append(result)
            _check_cancel(cancelled)
            try:
                actual = await _fetch_messages(source, channel_id, [message.id for message in stored])
            except RPCError as exc:
                raise CopyError(f"Cannot verify files in the assigned DB channel ({type(exc).__name__}).") from exc
            by_id = {item.id: item for item in actual if item and not getattr(item, "empty", False)}
            for expected in stored:
                current = by_id.get(expected.id)
                if (not current or getattr(getattr(current, "chat", None), "id", None) != channel_id or
                        _fingerprint(current) != _fingerprint(expected)):
                    raise CopyError("File not found or changed in the assigned DB channel.")
    except CopyError as exc:
        if uploaded:
            raise CopyError(f"{exc} Some uploaded files may remain in the DB channel.") from exc
        raise
    except RPCError as exc:
        raise CopyError(f"Target DB upload failed ({type(exc).__name__}); already uploaded files may remain.") from exc
    return stored


def _require_request_match(items, request_id, *, offer_forward=True):
    # A Telegram album is scoped to this source chat. An explicitly linked
    # album item also identifies its otherwise unlinked siblings.
    anchored_groups = {getattr(item, "media_group_id", None) for item in items
                       if getattr(item, "reply_to_message_id", None) == request_id and
                       getattr(item, "media_group_id", None)}
    direct = sum(getattr(item, "reply_to_message_id", None) == request_id for item in items)
    unverified = [item for item in items if getattr(item, "reply_to_message_id", None) != request_id and
                  (getattr(item, "reply_to_message_id", None) is not None or
                   getattr(item, "media_group_id", None) not in anchored_groups)]
    if unverified:
        grouped = sum(bool(getattr(item, "media_group_id", None)) for item in items)
        origins = [getattr(item, "forward_origin", None) for item in items]
        forwarded = sum(origin is not None for origin in origins)
        channel_origin = sum(getattr(origin, "type", None) == enums.MessageOriginType.CHANNEL and
                             bool(getattr(getattr(origin, "chat", None), "id", None)) and
                             bool(getattr(origin, "message_id", None)) for origin in origins)
        hint = (" If the exact file can be forwarded, send it here, run /single, and reply to it with the post link."
                if offer_forward else "")
        raise CopyError(f"Source bot did not link every file to this request. No post was published. "
                        f"Diagnostic: files={len(items)}, direct={direct}, grouped={grouped}, "
                        f"anchored_albums={len(anchored_groups)}, unverified={len(unverified)}, "
                        f"forwarded={forwarded}, channel_origin={channel_origin}.{hint}")


async def _verify_delivery(source, account_id, target_id, channel_id, link, stored, cancelled, *, strict=False):
    """Check what the target bot actually serves before publishing a new link."""
    payload = BOT_LINK.fullmatch(link).group(2)

    def delivery_key(message):
        kind = media_type(message)
        return kind, getattr(getattr(message, kind, None), "file_unique_id", None) if kind else None

    expected = [delivery_key(message) for message in stored]
    if any(not file_id for _, file_id in expected):
        raise CopyError("Could not verify the new link: uploaded media has no stable file ID. No post was published.")
    lock = _locks.setdefault((account_id, target_id), asyncio.Lock())
    async with lock:
        _check_cancel(cancelled)
        try:
            request = await source.send_message(target_id, f"/start {payload}")
            delivered = await _wait_for_candidates(source, target_id, request.id, cancelled)
        except (RPCError, CopyError) as exc:
            _check_cancel(cancelled)
            raise CopyError("Could not verify the new link in the target FileBot. Check its access requirements "
                            f"and DB channel {channel_id}. No post was published; uploaded files may remain.") from exc
        if strict:
            try:
                _require_request_match(delivered, request.id, offer_forward=False)
                delivered = await _confirm_messages(source, target_id, delivered)
            except CopyError as exc:
                raise CopyError(f"Could not verify the new link: target FileBot response did not match the "
                                f"verification request. {exc}") from exc
        if [delivery_key(message) for message in delivered] != expected:
            raise CopyError(f"The target FileBot returned different files. Check its DB channel {channel_id}. "
                            "No post was published; uploaded files may remain.")


async def convert_links(source, control, owner, messages, username, channel_id, cancelled=None, on_ambiguous="auto",
                        *, exact_file=None):
    # Keep accepting existing policy names; none can publish unverified files.
    if on_ambiguous not in ("auto", "select", "error"):
        raise ValueError("Invalid ambiguous-response policy")
    links = list(dict.fromkeys(link for message in messages for link in bot_links(message)))
    links = [link for link in links if BOT_LINK.fullmatch(link).group(1).lower() != username.lower()]
    if exact_file is not None and len(links) != 1:
        raise CopyError("An exact file requires a post with one source bot link to convert.")
    if not links:
        return messages
    logger.info("FileBot conversion started bot=@%s db_channel=%s", username, channel_id)
    try:
        account, target_bot = await _validate_target(source, username, channel_id)
    except CopyError:
        logger.warning("FileBot target validation failed bot=@%s db_channel=%s", username, channel_id)
        raise
    if exact_file is not None:
        if (getattr(getattr(exact_file, "from_user", None), "id", None) != owner or
                getattr(getattr(exact_file, "chat", None), "id", None) != owner or
                getattr(exact_file, "media_group_id", None) or
                getattr(exact_file, "has_protected_content", False) or not media_type(exact_file)):
            raise CopyError("Reply to one file you sent in your private chat with this bot.")
        stored = await _store(source, channel_id, [exact_file], cancelled, download_client=control)
        new_link = make_link(username, channel_id, [message.id for message in stored])
        await _verify_delivery(source, account.id, target_bot.id, channel_id, new_link, stored, cancelled)
        _check_cancel(cancelled)
        return [rewrite_message(message, {links[0]: new_link}) for message in messages]
    replacements = {}
    for link in links:
        _check_cancel(cancelled)
        match = BOT_LINK.fullmatch(link)
        source_username, payload = match.groups()
        try:
            source_bot = await source.get_chat(source_username)
            if source_bot.type != enums.ChatType.BOT:
                raise CopyError("The source deep link does not identify a Telegram bot.")
            lock = _locks.setdefault((account.id, source_bot.id), asyncio.Lock())
            async with lock:
                _check_cancel(cancelled)
                request = await source.send_message(source_bot.id, f"/start {payload}")
                candidates = await _wait_for_candidates(source, source_bot.id, request.id, cancelled)
                selected, stored, observed = [], [], []
                while True:
                    _require_request_match(candidates, request.id)
                    _check_cancel(cancelled)
                    checked = await _confirm_messages(source, source_bot.id, candidates)
                    _require_request_match(checked, request.id)
                    if (len(checked) < len(observed) or any(
                            before.id != after.id or _fingerprint(before) != _fingerprint(after) or
                            _provenance(before) != _provenance(after)
                            for before, after in zip(observed, checked))):
                        raise CopyError("Source files changed during upload; no link was created. Uploaded files may remain in the DB channel.")
                    if not checked[len(selected):]:
                        raise CopyError("A late source file disappeared; no link was created. Uploaded files may remain in the DB channel.")
                    stored.extend(await _store(source, channel_id, checked[len(selected):], cancelled))
                    selected = checked
                    _check_cancel(cancelled)
                    try:
                        latest = await _candidates(source, source_bot.id, request.id)
                        _require_request_match(latest, request.id)
                    except CopyError as exc:
                        raise CopyError(f"{exc} Uploaded files may remain in the DB channel.") from exc
                    if (len(latest) < len(selected) or any(
                            before.id != after.id or _fingerprint(before) != _fingerprint(after) or
                            _provenance(before) != _provenance(after)
                            for before, after in zip(selected, latest))):
                        raise CopyError("Source files changed during upload; no link was created. Uploaded files may remain in the DB channel.")
                    if len(latest) == len(selected):
                        break
                    observed = latest
                    candidates = await _wait_for_candidates(source, source_bot.id, request.id, cancelled)
                ids = [message.id for message in stored]
                new_link = make_link(username, channel_id, ids)
            # Release the source lock before acquiring the target lock so two
            # conversions with reversed bot roles cannot deadlock.
            await _verify_delivery(source, account.id, target_bot.id, channel_id, new_link, stored, cancelled)
            replacements[link] = new_link
            logger.info("FileBot delivery verified bot=@%s db_channel=%s message_ids=%s", username, channel_id, ids)
        except CopyError as exc:
            logger.warning("FileBot conversion failed bot=@%s db_channel=%s error=%s", username, channel_id, type(exc).__name__)
            raise
        except RPCError as exc:
            logger.warning("FileBot request failed bot=@%s db_channel=%s error=%s", username, channel_id, type(exc).__name__)
            raise CopyError(f"Source bot request failed ({type(exc).__name__}). Check source access.") from exc
    _check_cancel(cancelled)
    return [rewrite_message(message, replacements) for message in messages]
