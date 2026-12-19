"""Corning public /start format and Telegram post integrity checks."""

import base64
import hashlib
import json
from copy import copy

from pyrogram import enums, types


class Invalid(Exception):
    pass


def require(condition, reason="mapping mismatch"):
    if not condition:
        raise Invalid(reason)


def link_for(bot, db, ids):
    require(ids and 0 < ids[0] and len(ids) <= 10)
    require(
        ids == list(range(ids[0], ids[0] + len(ids))), "non-contiguous database album"
    )
    endpoints = ids if len(ids) == 1 else [ids[0], ids[-1]]
    raw = "get-" + "-".join(str(i * abs(db)) for i in endpoints)
    token = base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")
    require(len(token) <= 64, "Corning range exceeds Telegram start limit")
    return token, f"https://t.me/{bot}?start={token}"


ALBUM = {
    "video": types.InputMediaVideo,
    "photo": types.InputMediaPhoto,
    "document": types.InputMediaDocument,
    "audio": types.InputMediaAudio,
}


def media(m, *, allow_protected=False):
    require(
        m
        and not m.empty
        and m.chat
        and (
            allow_protected
            or (not m.has_protected_content and not m.chat.has_protected_content)
        ),
        "missing or protected post",
    )
    for kind in (*ALBUM, "animation"):
        item = getattr(m, kind, None)
        if item:
            require(item.file_unique_id and item.file_id, "missing file identity")
            return kind, item
    raise Invalid("unsupported media")


def identity(messages, chat, *, allow_protected=False):
    result = []
    for m in messages:
        kind, item = media(m, allow_protected=allow_protected)
        require(m.chat.id == chat)
        result.append([kind, item.file_unique_id])
    return result


def buttons(m):
    if isinstance(m.reply_markup, types.InlineKeyboardMarkup):
        rows = [
            [
                types.InlineKeyboardButton(b.text, url=b.url)
                for b in row
                if b.url and b.url.startswith(("https://", "http://"))
            ]
            for row in m.reply_markup.inline_keyboard
        ]
        if any(rows):
            return types.InlineKeyboardMarkup(list(filter(bool, rows)))


def fingerprint(messages, chat, *, allow_protected=False):
    data = [identity(messages, chat, allow_protected=allow_protected)]
    for m in messages:
        entities = [
            (
                e.type.name,
                e.offset,
                e.length,
                e.url,
                e.language,
                e.custom_emoji_id,
                getattr(e.user, "id", None),
            )
            for e in m.caption_entities or []
        ]
        data.append([m.id, m.media_group_id, m.caption, entities, str(buttons(m))])
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def caption(m, link, position):
    original = str(m.caption or "")
    entities = [copy(e) for e in m.caption_entities or []]
    if link and position == "before":
        prefix = link + ("\n\n" if original else "")
        for e in entities:
            e.offset += len(prefix)  # generated URL is ASCII
        text = prefix + original
    else:
        text = original + ("\n\n" if original and link else "") + link
    require(
        len(text.encode("utf-16-le")) <= 2048, "caption too long; original retained"
    )
    return {
        "caption": text,
        "caption_entities": entities,
        "parse_mode": enums.ParseMode.DISABLED,
    }


async def send(
    client,
    chat,
    messages,
    link="",
    position="after",
    media_messages=None,
    *,
    allow_source_protected=False,
):
    source_media = media_messages is None
    media_messages = messages if media_messages is None else media_messages
    require(len(media_messages) == len(messages), "media count mismatch")
    index = next((i for i, m in enumerate(messages) if m.caption), 0)
    parts = []
    for i, m in enumerate(messages):
        kind, _ = media(m, allow_protected=allow_source_protected)
        stored_kind, item = media(
            media_messages[i], allow_protected=source_media and allow_source_protected
        )
        require(kind == stored_kind, "media type mismatch")
        fields = caption(m, link if i == index else "", position)
        if len(messages) == 1:
            return [
                await client.send_cached_media(
                    chat,
                    item.file_id,
                    reply_markup=buttons(m),
                    has_spoiler=bool(m.has_media_spoiler),
                    **fields,
                )
            ]
        require(kind in ALBUM, "unsupported album")
        if kind in ("video", "photo"):
            fields["has_spoiler"] = bool(m.has_media_spoiler)
        parts.append(ALBUM[kind](item.file_id, **fields))
    return await client.send_media_group(chat, parts)
