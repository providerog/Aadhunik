"""Copy accessible Telegram posts and preserve supported content."""

import os
import tempfile

from pyrogram import enums
from pyrogram.errors import (RPCError, ChannelInvalid, ChannelPrivate, PeerIdInvalid,
                             ChatAdminRequired, ChatWriteForbidden, UserIsBlocked)
from pyrogram.types import InputMediaAudio, InputMediaDocument, InputMediaPhoto, InputMediaVideo


class CopyError(Exception):
    """The post cannot be copied faithfully."""


class SkipPost(Exception):
    """The post is intentionally excluded from this copy operation."""


MEDIA_TYPES = ("photo", "video", "document", "audio", "voice", "video_note", "sticker", "animation")
ALBUM_TYPES = {
    "photo": InputMediaPhoto,
    "video": InputMediaVideo,
    "document": InputMediaDocument,
    "audio": InputMediaAudio,
}
BOT_FILE_LIMIT = 2 * 1024 ** 3


def parse_destination(value, default_chat):
    if not value:
        return int(default_chat), None
    parts = str(value).strip().split("/")
    if len(parts) > 2 or not parts[0].lstrip("-").isdigit():
        raise CopyError("Invalid destination. Set a numeric chat ID, optionally followed by /topic ID.")
    if len(parts) == 2 and (not parts[1].isdigit() or int(parts[1]) <= 0):
        raise CopyError("Invalid destination topic ID.")
    return int(parts[0]), int(parts[1]) if len(parts) == 2 else None


def media_type(message):
    return next((name for name in MEDIA_TYPES if getattr(message, name, None)), None)


def check_message(message):
    if getattr(message, "empty", False) or getattr(message, "service", None):
        raise CopyError("Message is unavailable or is a service message.")
    if getattr(message, "reply_markup", None):
        raise CopyError("Posts with buttons cannot currently be copied unchanged.")
    if getattr(message, "paid_media", None):
        raise CopyError("Paid media cannot be copied unchanged.")
    for entity in (getattr(message, "entities", None) or []) + (getattr(message, "caption_entities", None) or []):
        if entity.type == enums.MessageEntityType.UNKNOWN:
            raise CopyError("The post contains unsupported formatting.")
    kind = media_type(message)
    if not kind and not getattr(message, "text", None):
        raise CopyError("This type of post cannot be copied unchanged.")
    media = getattr(message, kind, None) if kind else None
    if kind == "voice" and getattr(media, "waveform", None):
        raise CopyError("Voice waveform cannot currently be preserved.")
    if media and (getattr(media, "ttl_seconds", None) or getattr(media, "cover", None) or getattr(media, "start_timestamp", None)):
        raise CopyError("This media has a special cover, timestamp, or expiry that cannot be preserved.")
    return kind


def _caption(message):
    return {
        "caption": str(message.caption) if getattr(message, "caption", None) is not None else "",
        "caption_entities": getattr(message, "caption_entities", None),
        "parse_mode": enums.ParseMode.DISABLED,
    }


def _metadata(kind, message, thumb):
    media = getattr(message, kind)
    result = {}
    if kind in ("video", "animation"):
        for field in ("duration", "width", "height", "file_name"):
            value = getattr(media, field, None)
            if value is not None:
                result[field] = value
    if kind == "video":
        if getattr(media, "supports_streaming", None) is not None:
            result["supports_streaming"] = media.supports_streaming
    if kind == "audio":
        for field in ("duration", "performer", "title", "file_name"):
            value = getattr(media, field, None)
            if value is not None:
                result[field] = value
    if kind == "document" and getattr(media, "file_name", None):
        result["file_name"] = media.file_name
    if kind in ("voice", "video_note") and getattr(media, "duration", None) is not None:
        result["duration"] = media.duration
    if kind == "video_note" and getattr(media, "length", None) is not None:
        result["length"] = media.length
    if thumb and kind in ("video", "document", "audio", "animation", "video_note"):
        result["thumb"] = thumb
    if kind in ("photo", "video", "animation") and getattr(message, "has_media_spoiler", None):
        result["has_spoiler"] = True
    return result


SOURCE_ACCESS_ERRORS = (ChannelInvalid, ChannelPrivate, PeerIdInvalid)
DESTINATION_ACCESS_ERRORS = SOURCE_ACCESS_ERRORS + (ChatAdminRequired, ChatWriteForbidden, UserIsBlocked)


def _source_failure(stage, exc):
    detail = f"Source {stage} failed ({type(exc).__name__})."
    if isinstance(exc, SOURCE_ACCESS_ERRORS):
        detail += " Check that the /login account can access the source channel."
    return CopyError(detail)


async def _get_album(source, message):
    # Pyrofork 2.3.69 get_media_group sends zero and negative IDs for early
    # messages. Request only valid IDs, then select the original media group.
    first_id = max(1, message.id - 9)
    try:
        candidates = await source.get_messages(message.chat.id, list(range(first_id, message.id + 10)), replies=0)
    except RPCError as exc:
        raise _source_failure("album lookup", exc) from exc
    messages = [item for item in candidates if item is not None and
                getattr(item, "media_group_id", None) == message.media_group_id and
                getattr(getattr(item, "chat", None), "id", None) == message.chat.id]
    if len(messages) < 2 or not any(item.id == message.id for item in messages):
        raise CopyError("The complete original album could not be retrieved.")
    return sorted(messages, key=lambda item: item.id)


async def _send(target, method, destination, large, *args, **kwargs):
    try:
        return await getattr(target, method)(destination, *args, **kwargs)
    except RPCError as exc:
        detail = f"Destination send failed ({type(exc).__name__})."
        if isinstance(exc, DESTINATION_ACCESS_ERRORS):
            actor = "STRING account" if large else "sending bot configured with /setbot"
            if destination < 0:
                detail += f" Check the /settings destination ID and that the {actor} can post there."
            elif large:
                detail += f" Check that the {actor} can message the destination."
            else:
                detail += " Open the sending bot and press /start, or check the /settings destination ID."
        raise CopyError(detail) from exc


async def _download(source, message, kind, directory):
    media = getattr(message, kind)
    folder = os.path.join(directory, str(message.id))
    os.makedirs(folder, exist_ok=True)
    extensions = {"photo": ".jpg", "video": ".mp4", "audio": ".mp3", "voice": ".ogg",
                  "video_note": ".mp4", "animation": ".mp4", "sticker": ".webp"}
    default_name = "media_" + str(message.id) + extensions.get(kind, "")
    name = os.path.basename(getattr(media, "file_name", None) or default_name)
    if name in ("", ".", "..") or len(name.encode()) > 240:
        name = default_name
    try:
        path = await source.download_media(message, file_name=os.path.join(folder, name))
    except RPCError as exc:
        raise _source_failure("media download", exc) from exc
    if not path:
        raise CopyError("Media download failed.")
    thumb = None
    thumbs = getattr(media, "thumbs", None)
    if thumbs and kind in ("video", "document", "audio", "animation", "video_note"):
        try:
            thumb = await source.download_media(thumbs[-1].file_id, file_name=os.path.join(folder, "thumbnail.jpg"))
        except RPCError as exc:
            raise _source_failure("thumbnail download", exc) from exc
        if not thumb:
            raise CopyError("The original thumbnail could not be downloaded.")
    return path, thumb


async def copy_post(source, sender, message, destination, topic=None, large_sender=None, transform=None, cancelled=None, preprocess=None, *, before_send=None, after_send=None, resolved_album=None):
    """Copy a post or its complete album, with an optional link transform."""
    if resolved_album is not None:
        messages = resolved_album
    elif getattr(message, "media_group_id", None):
        messages = await _get_album(source, message)
    else:
        messages = [message]
    if preprocess:
        original_ids = [item.id for item in messages]
        try:
            messages = preprocess(messages)
        except SkipPost as exc:
            exc.message_ids = original_ids
            raise
        if [item.id for item in messages] != original_ids:
            raise CopyError("The prepared post is incomplete or out of order.")
    kinds = [check_message(item) for item in messages]
    if len(messages) > 1 and any(kind not in ALBUM_TYPES for kind in kinds):
        raise CopyError("This album contains an unsupported media type.")
    if len(messages) > 1 and len({bool(getattr(item, "invert_media", False)) for item in messages}) > 1:
        raise CopyError("This album has caption placement that cannot be preserved.")
    large = any(getattr(getattr(item, kind, None), "file_size", 0) and
                getattr(getattr(item, kind, None), "file_size", 0) > BOT_FILE_LIMIT
                for item, kind in zip(messages, kinds) if kind)
    if large and not large_sender:
        raise CopyError("A file exceeds 2 GiB; configure the premium STRING account and give it access to the destination.")
    if any(kind in ("sticker", "video_note") and getattr(item, "caption", None)
           for item, kind in zip(messages, kinds)):
        raise CopyError("This media caption cannot be preserved.")
    if transform:
        messages = await transform(messages)
        if len(messages) != len(kinds):
            raise CopyError("The transformed post is incomplete.")
    def check_cancel():
        if cancelled and cancelled():
            raise CopyError("Copy cancelled.")
    check_cancel()
    target = large_sender if large else sender
    reply = {"reply_to_message_id": topic} if topic else {}
    async def publish(method, *args, **kwargs):
        check_cancel()
        if before_send:
            await before_send()
        result = await _send(target, method, destination, large, *args, **kwargs)
        if after_send:
            await after_send(result if isinstance(result, list) else [result])

    with tempfile.TemporaryDirectory(prefix="telegram-copy-") as directory:
        if len(messages) > 1:
            album = []
            for item, kind in zip(messages, kinds):
                path, thumb = await _download(source, item, kind, directory)
                album.append(ALBUM_TYPES[kind](path, **_caption(item), **_metadata(kind, item, thumb)))
                check_cancel()
            await publish("send_media_group", album,
                        invert_media=getattr(messages[0], "invert_media", None), **reply)
        elif kinds[0]:
            item, kind = messages[0], kinds[0]
            path, thumb = await _download(source, item, kind, directory)
            check_cancel()
            kwargs = _metadata(kind, item, thumb)
            if kind == "document":
                kwargs["force_document"] = True
            if kind not in ("sticker", "video_note"):
                kwargs.update(_caption(item))
            elif getattr(item, "caption", None):
                raise CopyError("This media caption cannot be preserved.")
            if kind in ("photo", "video", "animation"):
                kwargs["invert_media"] = getattr(item, "invert_media", None)
            await publish("send_" + kind, path, **kwargs, **reply)
        else:
            item = messages[0]
            await publish("send_message", str(item.text),
                        entities=getattr(item, "entities", None), parse_mode=enums.ParseMode.DISABLED, **reply)
    return {item.id for item in messages}
