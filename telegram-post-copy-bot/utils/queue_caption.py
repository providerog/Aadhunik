"""Prepare copied posts with only their first bot deep link."""

from copy import copy

from pyrogram import enums
from pyrogram.types import MessageEntity

from utils.link_rewrite import BOT_LINK, _fields, _length, _links, bot_links
from utils.post_copy import CopyError, SkipPost, media_type


PREFIX = "Here is your link🖇️:\n\n"


def _first_bot_link(messages):
    for index, message in enumerate(messages):
        text_field, entities_field = _fields(message)
        text = str(getattr(message, text_field, None) or "")
        links = sorted(_links(text, getattr(message, entities_field, None) or []),
                       key=lambda item: (item[1], item[2]))
        if links:
            first = links[0]
            if any(item[1] == first[1] and item[0] != first[0] for item in links[1:]):
                raise CopyError("The first bot link is ambiguous.")
            return index, first[0]
        markup = getattr(message, "reply_markup", None)
        for row in getattr(markup, "inline_keyboard", None) or []:
            for button in row:
                url = getattr(button, "url", None)
                if isinstance(url, str) and BOT_LINK.fullmatch(url):
                    return index, url
    return None, None


def first_bot_link(messages):
    return _first_bot_link(messages)[1]


def prepare_queue_post(messages):
    """Keep media and only the first source bot link; skip posts without one."""
    link_index, link = _first_bot_link(messages)
    if not link:
        raise SkipPost("No bot link in this post.")
    prepared = []
    for index, message in enumerate(messages):
        item = copy(message)
        item.reply_markup = None
        item.entities = None
        item.caption_entities = None
        kind = media_type(item)
        if kind:
            if index == link_index and kind in ("sticker", "video_note"):
                raise CopyError("This media type cannot carry the requested link caption.")
            item.text = None
            item.caption = link if index == link_index else None
        else:
            item.caption = None
            item.text = link if index == link_index else None
        prepared.append(item)
    return prepared


def format_queue_post(messages, target_username):
    """Attach the quoted target link to the original album item."""
    links = [(index, link) for index, message in enumerate(messages) for link in bot_links(message)]
    if len(links) != 1:
        raise CopyError("The target bot link could not be identified.")
    link_index, url = links[0]
    match = BOT_LINK.fullmatch(url)
    if not match or match.group(1).casefold() != target_username.casefold():
        raise CopyError("The link does not belong to the selected file bot.")
    return format_post_link(messages, link_index, url)


def format_post_link(messages, link_index, url):
    text = PREFIX + url
    entities = [
        MessageEntity(type=enums.MessageEntityType.BLOCKQUOTE, offset=0, length=_length(text)),
        MessageEntity(type=enums.MessageEntityType.URL, offset=_length(PREFIX), length=_length(url)),
    ]
    formatted = []
    for index, message in enumerate(messages):
        item = copy(message)
        item.reply_markup = None
        if media_type(item):
            item.text = None
            item.caption = text if index == link_index else None
            item.caption_entities = entities if index == link_index else None
        else:
            item.caption = None
            item.text = text if index == link_index else None
            item.entities = entities if index == link_index else None
        formatted.append(item)
    return formatted
