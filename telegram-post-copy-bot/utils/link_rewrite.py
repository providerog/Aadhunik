"""Find and replace bot deep links while preserving Telegram text entities."""

from copy import copy
import re

from pyrogram import enums
from pyrogram.types import MessageEntity

from utils.post_copy import CopyError


BOT_LINK = re.compile(
    r"https?://(?:t\.me|telegram\.me)/([a-z][a-z0-9_]{1,28}bot)\?start=([a-z0-9_-]{1,64})(?![a-z0-9_&?=/%-])",
    re.IGNORECASE,
)
BOT_LINK_IN_TEXT = re.compile(r"(?<![a-z0-9_/?=&])" + BOT_LINK.pattern, re.IGNORECASE)


def _length(text):
    return len(text.encode("utf-16-le")) // 2


def _slice(text, start, end):
    data = text.encode("utf-16-le")
    if start < 0 or end < start or end * 2 > len(data):
        raise CopyError("The post has invalid formatting boundaries.")
    try:
        return data[start * 2:end * 2].decode("utf-16-le")
    except UnicodeDecodeError as exc:
        raise CopyError("The post has invalid formatting boundaries.") from exc


def _fields(message):
    if getattr(message, "text", None) is not None:
        return "text", "entities"
    return "caption", "caption_entities"


def _links(text, entities):
    links = []
    occupied = []
    for entity in entities:
        start, end = entity.offset, entity.offset + entity.length
        visible = _slice(text, start, end)
        if entity.type in (enums.MessageEntityType.URL, enums.MessageEntityType.TEXT_LINK):
            occupied.append((start, end))
            url = visible if entity.type == enums.MessageEntityType.URL else entity.url
            if url and BOT_LINK.fullmatch(url):
                links.append((url, start, end, entity.type))
    for match in BOT_LINK_IN_TEXT.finditer(text):
        start, end = _length(text[:match.start()]), _length(text[:match.end()])
        if any(start < b and end > a for a, b in occupied):
            continue
        links.append((match.group(), start, end, None))
    return links


def bot_links(message):
    text_field, entities_field = _fields(message)
    text = str(getattr(message, text_field, None) or "")
    return [link[0] for link in _links(text, getattr(message, entities_field, None) or [])]


def rewrite_message(message, replacements):
    text_field, entities_field = _fields(message)
    value = getattr(message, text_field, None)
    if value is None:
        return message
    text = str(value)
    original = list(getattr(message, entities_field, None) or [])
    entities = [copy(entity) for entity in original]
    links = _links(text, original)
    edits = []
    for url, start, end, kind in links:
        if url not in replacements:
            continue
        replacement = replacements[url]
        if not isinstance(replacement, str) or not BOT_LINK.fullmatch(replacement):
            raise CopyError("The replacement bot link is invalid.")
        if kind == enums.MessageEntityType.TEXT_LINK:
            for before, after in zip(original, entities):
                if before.type == kind and before.offset == start and before.length == end - start and before.url == url:
                    after.url = replacement
        else:
            edits.append((start, end, replacement))
            if kind is None:
                entities.append(MessageEntity(type=enums.MessageEntityType.URL, offset=start, length=end-start))
    edits.sort()
    for before, after in zip(edits, edits[1:]):
        if before[1] > after[0]:
            raise CopyError("The post has overlapping links that cannot be changed safely.")

    def moved(position):
        delta = 0
        for start, end, replacement in edits:
            if start < position < end:
                raise CopyError("Formatting overlaps a bot link and cannot be preserved.")
            if end <= position:
                delta += _length(replacement) - (end - start)
        return position + delta

    for entity in entities:
        start, end = entity.offset, entity.offset + entity.length
        _slice(text, start, end)
        entity.offset = moved(start)
        entity.length = moved(end) - entity.offset
    data = text.encode("utf-16-le")
    for start, end, replacement in reversed(edits):
        data = data[:2 * start] + replacement.encode("utf-16-le") + data[2 * end:]
    result = copy(message)
    setattr(result, text_field, data.decode("utf-16-le"))
    setattr(result, entities_field, entities or None)
    return result
