"""Owner-only serial queue for Telegram posts and post links."""

import asyncio
from collections import deque
from dataclasses import dataclass, field

from pyrogram import enums, filters

from config import OWNER_ID
from plugins import batch
from plugins.settings import active_conversations
from shared_client import app
from utils import maintenance
from utils.batch_range import parse_batch_link
from utils.bot_ui import CommandMessage, queue_keyboard
from utils.custom_filters import get_user_step
from utils.link_rewrite import bot_links
from utils.post_copy import CopyError, media_type


@dataclass
class QueueItem:
    kind: str
    value: object
    order: tuple = (0, 0)


@dataclass
class OwnerQueue:
    owner: int
    source: object
    sender: object
    pending: deque = field(default_factory=deque)
    event: asyncio.Event = field(default_factory=asyncio.Event)
    paused: bool = False
    closed: bool = False
    success: int = 0
    skipped: int = 0
    current: object = None
    albums: dict = field(default_factory=dict)
    task: object = None


queues = {}


def parse_input(message):
    """Preserve the order of submitted links; accept forwarded or received posts."""
    if getattr(message, 'forward_origin', None) or media_type(message):
        return [QueueItem('message', message)]
    text = str(getattr(message, 'text', None) or '').strip()
    if not text:
        raise ValueError('Send Telegram post links or a post to queue.')
    tokens = text.split()
    parsed = []
    for token in tokens:
        try:
            parsed.append(parse_batch_link(token, batch.E))
        except ValueError:
            parsed.append(None)
    if any(item is not None for item in parsed):
        if any(item is None for item in parsed):
            raise ValueError('Send only valid post links, one per line, or send a post separately.')
        return [QueueItem('link', value) for value in parsed]
    if 't.me/' in text.lower() and not bot_links(message):
        raise ValueError('The Telegram post link is invalid. Send a valid post link or the post itself.')
    return [QueueItem('message', message)]


async def _resolve(state, item):
    if item.kind == 'link':
        chat, post_id, kind = item.value
        post = await batch.get_msg(state.sender, state.source, chat, post_id, kind)
        return post, state.source, chat, kind
    received = item.value
    origin = getattr(received, 'forward_origin', None)
    origin_chat = getattr(getattr(origin, 'chat', None), 'id', None)
    origin_id = getattr(origin, 'message_id', None)
    if origin_chat and origin_id:
        original = await batch.get_msg(state.sender, state.source, origin_chat, origin_id, 'private')
        if original:
            return original, state.source, origin_chat, 'private'
    if getattr(received, 'media_group_id', None):
        raise CopyError('Cannot verify the complete forwarded album. Send its original channel post link.')
    # Use the control bot's copy when a forward's original channel is hidden or inaccessible.
    return received, app, getattr(getattr(received, 'chat', None), 'id', state.owner), 'private'


async def _process(state, item):
    post, post_source, chat, kind = await _resolve(state, item)
    if not post:
        return 'Error: Post not found or /login account has no source access.'
    group = getattr(post, 'media_group_id', None)
    group_key = (getattr(getattr(post, 'chat', None), 'id', chat), group) if group else None
    if group_key and group_key in state.albums:
        return state.albums[group_key]
    result = await batch.process_msg(state.sender, state.source, post, str(state.owner), kind,
                                     state.owner, chat, post_source=post_source, on_ambiguous='error',
                                     queue_format=True)
    if result in ('Copied.', 'Skipped.') and group_key:
        state.albums[group_key] = result
    return result


async def _notify(owner, text, reply_markup=None):
    try:
        options = {'reply_markup': reply_markup} if reply_markup else {}
        await app.send_message(owner, text, parse_mode=enums.ParseMode.DISABLED, **options)
    except Exception:
        # A temporary notification failure must not discard pending work.
        pass


async def _worker(state):
    key = ('copy', state.owner)
    finished = False
    try:
        while not maintenance.is_cancelled(key):
            if not state.closed or state.paused or not state.pending:
                if state.closed and not state.pending:
                    finished = True
                    break
                state.event.clear()
                try:
                    await asyncio.wait_for(state.event.wait(), timeout=1)
                except asyncio.TimeoutError:
                    pass
                continue
            state.current = state.pending[0]
            try:
                result = await _process(state, state.current)
            except CopyError as exc:
                result = f'Error: {exc}'
            except Exception as exc:
                result = f'Error processing post ({type(exc).__name__}).'
            state.current = None
            if maintenance.is_cancelled(key):
                break
            if result == 'Copied.':
                state.pending.popleft()
                state.success += 1
                if state.success == 1 or state.success % 10 == 0:
                    await _notify(state.owner, f'Queue: {state.success} processed; {len(state.pending)} waiting.')
            elif result == 'Skipped.':
                state.pending.popleft()
                state.skipped += 1
                if state.skipped == 1 or state.skipped % 10 == 0:
                    await _notify(state.owner, f'Queue: {state.skipped} skipped (no bot link); {len(state.pending)} waiting.')
            else:
                state.paused = True
                await _notify(state.owner, f'Queue paused: {result}\n'
                              'Check the source and destination. Use /queue retry or /queue skip. '
                              'Check the destination before retrying to avoid duplicates.',
                              reply_markup=queue_keyboard(paused=True))
    finally:
        cancelled = maintenance.is_cancelled(key)
        queues.pop(state.owner, None)
        maintenance.end_work(key)
        if cancelled:
            await _notify(state.owner, f'Queue cancelled. Processed: {state.success}; '
                          f'not processed: {len(state.pending)}. Check the destination before retrying.')
        elif finished:
            await _notify(state.owner, f'Queue finished. Processed: {state.success}; skipped: {state.skipped}.')
        else:
            await _notify(state.owner, f'Queue stopped unexpectedly. Processed: {state.success}; '
                          f'not processed: {len(state.pending)}. Check the destination before retrying.')


@app.on_message(filters.command('queue') & filters.private)
async def queue_command(_, message):
    if not message.from_user or message.from_user.id not in OWNER_ID:
        return
    owner = message.from_user.id
    args = message.command[1:]
    state = queues.get(owner)
    if not args:
        if state:
            await message.reply_text(f'Queue active: {len(state.pending)} waiting; '
                                     + ('paused.' if state.paused else 'processing or waiting.'))
            return
        if owner in batch.Z or batch.is_user_active(owner) or get_user_step(owner) or owner in active_conversations:
            await message.reply_text('Finish the current copy, login or settings conversation before starting a queue.')
            return
        if not maintenance.begin_work(('copy', owner)):
            await message.reply_text('A copy or update is already running.')
            return
        try:
            sender = await batch.get_ubot(owner)
            source = await batch.get_uclient(owner)
            if not sender or not source:
                await message.reply_text('Configure /setbot and /login before starting a queue.')
                maintenance.end_work(('copy', owner))
                return
            if maintenance.is_cancelled(('copy', owner)):
                maintenance.end_work(('copy', owner))
                return
            state = OwnerQueue(owner, source, sender)
            queues[owner] = state
            state.task = asyncio.create_task(_worker(state))
        except Exception:
            maintenance.end_work(('copy', owner))
            raise
        await message.reply_text(
            '<b>✦ 𝐐𝐮𝐞𝐮𝐞 𝐑𝐞𝐚𝐝𝐲 ✦</b>\n\n'
            '<blockquote>Post links alag lines mein bhejein, ya posts forward karein.</blockquote>\n\n'
            'Sabhi Added confirmations ke baad ▶️ Start dabayein ya /queue done bhejein.\n'
            '/stop se queue rukegi. Restart par queue clear ho jayegi.',
            parse_mode=enums.ParseMode.HTML, reply_markup=queue_keyboard())
        return
    if len(args) != 1 or args[0].lower() not in ('done', 'status', 'retry', 'skip'):
        await message.reply_text('Use /queue, /queue status, /queue done, /queue retry or /queue skip.')
        return
    if not state:
        await message.reply_text('No active queue. Send /queue to start one.')
        return
    action = args[0].lower()
    if action == 'status':
        await message.reply_text(f'Queue: {state.success} processed, {state.skipped} skipped, '
                                 f'{len(state.pending)} waiting; ' +
                                 ('paused.' if state.paused else 'processing.' if state.closed else 'collecting posts.'))
    elif action == 'done':
        if state.closed:
            await message.reply_text('Queue is already processing. Use /queue status for progress.')
            return
        state.pending = deque(sorted(state.pending, key=lambda item: item.order))
        state.closed = True
        state.event.set()
        await message.reply_text('Queue is closed to new posts. Processing will start in received order.')
    elif not state.paused:
        await message.reply_text('The queue is not paused.')
    elif action == 'retry':
        state.paused = False
        state.event.set()
        await message.reply_text('Retrying the paused post.')
    elif action == 'skip':
        state.pending.popleft()
        state.skipped += 1
        state.paused = False
        state.event.set()
        await message.reply_text('Skipped the paused post.')


@app.on_callback_query(filters.regex(r'^qctl:(done|status|retry|skip)$'))
async def queue_control_callback(client, query):
    owner = getattr(getattr(query, 'from_user', None), 'id', None)
    message = getattr(query, 'message', None)
    if owner not in OWNER_ID or getattr(getattr(message, 'chat', None), 'id', None) != owner:
        await query.answer('This menu is only available to the owner.', show_alert=True)
        return
    action = query.data.split(':', 1)[1]
    await query.answer()
    request = CommandMessage(query, ['queue', action])
    await queue_command(client, request)


@app.on_message(filters.private & filters.incoming, group=1)
async def queue_input(_, message):
    owner = getattr(getattr(message, 'from_user', None), 'id', None)
    state = queues.get(owner)
    if owner not in OWNER_ID or not state or get_user_step(owner) or owner in active_conversations:
        return
    text = getattr(message, 'text', None)
    if text and text.lstrip().startswith('/'):
        return
    if state.closed:
        await message.reply_text('Queue is closed to new posts. Wait for it to finish, then send /queue.')
        return
    try:
        items = parse_input(message)
    except ValueError as exc:
        await message.reply_text(str(exc))
        return
    input_id = getattr(message, 'id', None)
    if not isinstance(input_id, int):
        await message.reply_text('Could not identify this input message. Please resend it.')
        return
    for index, item in enumerate(items):
        item.order = (input_id, index)
    state.pending.extend(items)
    state.event.set()
    await message.reply_text(f'Added {len(items)} post(s). Queue has {len(state.pending)} waiting.')
