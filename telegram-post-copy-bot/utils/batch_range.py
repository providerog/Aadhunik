"""Validate two Telegram post links as an inclusive batch range."""

import re


POST_LINK = re.compile(r'https://t\.me/(?:c/\d+|[A-Za-z0-9_]+)/(?:\d+/)?\d+/?(?:\?[^\s#]*)?')


def parse_batch_link(link, parser):
    if not POST_LINK.fullmatch(link):
        raise ValueError('Send valid Telegram post links.')
    chat, post_id, kind = parser(link)
    if not chat or not isinstance(post_id, int) or post_id < 1 or kind not in ('public', 'private'):
        raise ValueError('Send valid Telegram post links.')
    return chat, post_id, kind


def parse_batch_range(start_link, end_link, parser):
    start_chat, start_id, start_kind = parse_batch_link(start_link, parser)
    end_chat, end_id, end_kind = parse_batch_link(end_link, parser)
    if start_kind != end_kind or str(start_chat).casefold() != str(end_chat).casefold():
        raise ValueError('Both links must be from the same channel or group.')
    if end_id < start_id:
        raise ValueError('The end link must come after the start link.')
    return start_chat, start_id, end_id - start_id + 1, start_kind
