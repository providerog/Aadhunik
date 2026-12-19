# Copyright (c) 2025 devgagan : https://github.com/devgaganin.  
# Licensed under the GNU General Public License v3.0.  
# See LICENSE file in the repository root for full license text.

import os, re, time, asyncio, json, asyncio 
from pyrogram import Client, enums, filters
from pyrogram.types import Message
from pyrogram.errors import PeerIdInvalid, UserNotParticipant
from config import API_ID, API_HASH, LOG_GROUP, STRING, FORCE_SUB, FREEMIUM_LIMIT, PREMIUM_LIMIT, ENABLE_PREMIUM
from utils.func import get_user_data, save_user_data
from utils.func import get_user_data_key, is_premium_user, E
from shared_client import app as X
from utils.post_copy import CopyError, SkipPost, copy_post, parse_destination
from utils.queue_caption import prepare_queue_post, format_queue_post
from utils.file_scraper import convert_links
from utils.file_selection import cancel_selection
from utils.link_rewrite import bot_links
from utils.batch_range import parse_batch_link, parse_batch_range
from utils import maintenance, batch_progress
from utils.batch_media import prepare_media
from utils.post_copy import _get_album
from utils.queue_caption import format_post_link
from io import BytesIO
from plugins.start import subscribe as sub
from utils.custom_filters import login_in_progress
from utils.encrypt import dcs, ecs
from typing import Dict, Any, Optional


Y = None if not STRING else __import__('shared_client').userbot
Z, P, UB, UC, emp = {}, {}, {}, {}, {}

ACTIVE_USERS = {}
ACTIVE_USERS_FILE = "active_users.json"

# fixed directory file_name problems 
def sanitize(filename):
    return re.sub(r'[<>:"/\\|?*\']', '_', filename).strip(" .")[:255]

def load_active_users():
    try:
        if os.path.exists(ACTIVE_USERS_FILE):
            with open(ACTIVE_USERS_FILE, 'r') as f:
                return json.load(f)
        return {}
    except Exception:
        return {}

async def save_active_users_to_file():
    try:
        with open(ACTIVE_USERS_FILE, 'w') as f:
            json.dump(ACTIVE_USERS, f)
    except Exception as e:
        print(f"Error saving active users: {e}")

async def add_active_batch(user_id: int, batch_info: Dict[str, Any]):
    ACTIVE_USERS[str(user_id)] = batch_info
    await save_active_users_to_file()

def is_user_active(user_id: int) -> bool:
    return str(user_id) in ACTIVE_USERS

async def update_batch_progress(user_id: int, current: int, success: int):
    if str(user_id) in ACTIVE_USERS:
        ACTIVE_USERS[str(user_id)]["current"] = current
        ACTIVE_USERS[str(user_id)]["success"] = success
        await save_active_users_to_file()

async def request_batch_cancel(user_id: int):
    if str(user_id) in ACTIVE_USERS:
        ACTIVE_USERS[str(user_id)]["cancel_requested"] = True
        await save_active_users_to_file()
        return True
    return False

def should_cancel(user_id: int) -> bool:
    user_str = str(user_id)
    return user_str in ACTIVE_USERS and ACTIVE_USERS[user_str].get("cancel_requested", False)

async def remove_active_batch(user_id: int):
    if str(user_id) in ACTIVE_USERS:
        del ACTIVE_USERS[str(user_id)]
        await save_active_users_to_file()

def get_batch_info(user_id: int) -> Optional[Dict[str, Any]]:
    return ACTIVE_USERS.get(str(user_id))

ACTIVE_USERS = load_active_users()

async def upd_dlg(c):
    try:
        async for _ in c.get_dialogs(limit=100): pass
        return True
    except Exception as e:
        print(f'Failed to update dialogs: {e}')
        return False

# fixed the old group of 2021-2022 extraction 🌝 (buy krne ka fayda nhi ab old group) ✅ 
async def get_msg(c, u, i, d, lt):
    # Use the logged-in source account, including for public links.
    if not u:
        return None
    try:
        chat_id = int(i) if str(i).lstrip('-').isdigit() else i
        try:
            result = await u.get_messages(chat_id, int(d))
        except Exception:
            # A fresh in-memory session may not yet know a private channel's peer.
            async for _ in u.get_dialogs():
                pass
            result = await u.get_messages(chat_id, int(d))
        return result if result and not getattr(result, 'empty', False) else None
    except Exception:
        return None


async def get_ubot(uid):
    bt = await get_user_data_key(uid, "bot_token", None)
    if not bt: return None
    if uid in UB: return UB.get(uid)
    try:
        bot = Client(f"user_{uid}", bot_token=bt, api_id=API_ID, api_hash=API_HASH)
        await bot.start()
        UB[uid] = bot
        return bot
    except Exception as e:
        print(f"Error starting bot for user {uid}: {e}")
        return None

async def get_uclient(uid):
    if uid in UC:
        return UC[uid]
    ud = await get_user_data(uid)
    stored = ud.get('session_string') if ud else None
    if not stored:
        return None
    legacy = False
    try:
        try:
            session_string = dcs(stored)
        except Exception:
            # Older versions of /settings saved the session string as plaintext.
            session_string = stored
            legacy = True
        client = Client(f'{uid}_client', api_id=API_ID, api_hash=API_HASH,
                        device_model='v3saver', session_string=session_string, in_memory=True)
        await client.start()
        if legacy:
            await save_user_data(uid, 'session_string', ecs(session_string))
        UC[uid] = client
        return client
    except Exception:
        return None


async def process_msg(c, u, m, d, lt, uid, i, copied_ids=None, post_source=None, on_ambiguous="auto", queue_format=True, skipped_ids=None, *, exact_file=None):
    try:
        cfg_chat = await get_user_data_key(uid, 'chat_id', None)
        destination, topic = parse_destination(cfg_chat, d)
        cancelled = lambda: maintenance.is_cancelled(('copy', uid))
        copy_options = {'preprocess': prepare_queue_post} if queue_format else {}
        filebots = await get_user_data_key(uid, 'file_sharing_bots', None)
        active = filebots.get('active') if isinstance(filebots, dict) else None
        if exact_file is not None and not active:
            raise CopyError('Select a target FileBot before processing an exact file.')
        if active:
            bots = filebots.get('bots', {})
            channel = bots.get(active) if isinstance(bots, dict) else None
            invalid_channel = not isinstance(channel, int) or channel >= 0
            if invalid_channel and not queue_format:
                raise CopyError('Set the selected file bot DB channel using /filebot add.')
            async def transform(messages):
                if invalid_channel:
                    raise CopyError('Set the selected file bot DB channel using /filebot add.')
                options = {} if exact_file is None else {"exact_file": exact_file}
                converted = await convert_links(u, X, uid, messages, active, channel, cancelled=cancelled, on_ambiguous=on_ambiguous, **options)
                return format_queue_post(converted, active) if queue_format else converted
            ids = await copy_post(post_source or u, c, m, destination, topic, large_sender=Y, transform=transform, cancelled=cancelled, **copy_options)
        elif on_ambiguous == 'error' or queue_format:
            async def require_filebot(messages):
                if any(bot_links(item) for item in messages):
                    raise CopyError('Set a target file bot with /filebot add before converting bot links.')
                return messages
            ids = await copy_post(post_source or u, c, m, destination, topic, large_sender=Y, transform=require_filebot, cancelled=cancelled, **copy_options)
        else:
            ids = await copy_post(post_source or u, c, m, destination, topic, large_sender=Y, cancelled=cancelled)
        if copied_ids is not None:
            copied_ids.update(ids)
        return 'Copied.'
    except SkipPost as exc:
        if skipped_ids is not None:
            skipped_ids.update(getattr(exc, 'message_ids', ()))
        return 'Skipped.'
    except CopyError as exc:
        return f'Error: {exc}'
    except Exception as exc:
        return f'Error copying post ({type(exc).__name__}). Check source access and destination posting permissions.'


@X.on_message(filters.command(['batch', 'single']))
async def process_cmd(c, m):
    uid = m.from_user.id
    cmd = m.command[0]
    args = m.command[1:]
    if cmd == 'batch' and args:
        if not m.chat or m.chat.id != uid:
            return
        if args == ['status']:
            await report_batch(m, await batch_progress.latest(uid))
            return
        if args in (['retry'], ['verify']):
            if uid in Z or maintenance.is_working(('copy', uid)):
                await m.reply_text('Finish the current batch first.')
                return
            run = await batch_progress.latest(uid)
            if not run:
                await m.reply_text('No saved batch.')
                return
            if args == ['verify']:
                results = list(run['results'].values())
                if (not run['trial'] or not run.get('finished') or not 3 <= len(results) <= 5
                        or any(result['state'] != 'published' or not result.get('link') for result in results)):
                    await m.reply_text('A completed trial with 3–5 verified posts is required.')
                    return
                await batch_progress.approve(uid, run['scope'])
                await m.reply_text('Trial accepted. You can now submit the full range.')
                return
            Z[uid] = {'cid': run['input_channel'], 'sid': run['start'], 'lt': run['kind']}
            await run_batch(c, m, uid, run['count'], resume=run)
            return
        if args != ['trial']:
            await m.reply_text('Use /batch, /batch trial, /batch status, /batch retry or /batch verify.')
            return
    
    if ENABLE_PREMIUM and FREEMIUM_LIMIT == 0 and not await is_premium_user(uid):
        await m.reply_text("This bot does not provide free servies, get subscription from OWNER")
        return
    
    if await sub(c, m) == 1: return
    pro = await m.reply_text('Doing some checks hold on...')
    
    if is_user_active(uid) or maintenance.is_working(('copy', uid)):
        await pro.edit('You have an active task. Use /stop to cancel it.')
        return
    
    ubot = await get_ubot(uid)
    if not ubot:
        await pro.edit('Add your bot with /setbot first')
        return
    
    Z[uid] = {'step': 'start' if cmd == 'batch' else 'start_single', 'trial': args == ['trial']}
    await pro.edit('Send the start and end post links in one message (or send them one at a time).' if cmd == 'batch' else 'Send the post link. If automatic matching fails, run /single again and send the post link as a reply to the exact file you forwarded here.')

@X.on_message(filters.command(['cancel', 'stop']) & ~login_in_progress)
async def cancel_cmd(c, m):
    uid = m.from_user.id
    if maintenance.request_cancel(('copy', uid)):
        cancel_selection(uid)
        if is_user_active(uid):
            await request_batch_cancel(uid)
        await m.reply_text('Cancellation requested. The current transfer may finish, but no next upload or post will start.')
        return
    if cancel_selection(uid):
        if is_user_active(uid):
            await request_batch_cancel(uid)
        await m.reply_text('Media selection cancelled; the current copy will stop.')
        return
    if is_user_active(uid):
        if await request_batch_cancel(uid):
            await m.reply_text('Cancellation requested. The current batch will stop after the current download completes.')
        else:
            await m.reply_text('Failed to request cancellation. Please try again.')
    elif uid in Z:
        Z.pop(uid, None)
        await m.reply_text('Request cancelled.')
    else:
        await m.reply_text('No active batch process found.')

@X.on_message(filters.text & filters.private & ~login_in_progress & ~filters.command([
    'start', 'batch', 'cancel', 'login', 'logout', 'stop', 'set', 
    'pay', 'redeem', 'gencode', 'single', 'generate', 'keyinfo', 'encrypt', 'decrypt', 'keys', 'setbot', 'rembot', 'update', 'filebot', 'queue']))
async def text_handler(c, m):
    uid = m.from_user.id
    if uid not in Z: return
    s = Z[uid].get('step')
    x = await get_ubot(uid)
    if not x:
        await m.reply("Add your bot /setbot `token`")
        return

    if s == 'start':
        links = m.text.split()
        if len(links) not in (1, 2):
            await m.reply_text('Send a start link and an end link from the same channel.')
            return
        try:
            if len(links) == 1:
                parse_batch_link(links[0], E)
                Z[uid].update({'step': 'end', 'start_link': links[0]})
                await m.reply_text('Send the end post link.')
                return
            i, start, count, lt = parse_batch_range(links[0], links[1], E)
        except ValueError as exc:
            await m.reply_text(str(exc))
            return
        Z[uid].update({'step': 'count', 'cid': i, 'sid': start, 'lt': lt})
        await run_batch(c, m, uid, count)

    elif s == 'end':
        if m.text.isdigit():
            # Accept the previous start-link/count workflow for compatibility.
            i, start, lt = parse_batch_link(Z[uid]['start_link'], E)
            count = int(m.text)
        else:
            try:
                i, start, count, lt = parse_batch_range(Z[uid]['start_link'], m.text.strip(), E)
            except ValueError as exc:
                await m.reply_text(str(exc))
                return
        Z[uid].update({'step': 'count', 'cid': i, 'sid': start, 'lt': lt})
        await run_batch(c, m, uid, count)

    elif s == 'start_single':
        try:
            i, d, lt = parse_batch_link(m.text.strip(), E)
        except ValueError as exc:
            await m.reply_text(str(exc))
            Z.pop(uid, None)
            return

        Z[uid].update({'step': 'process_single', 'cid': i, 'sid': d, 'lt': lt})
        i, s, lt = Z[uid]['cid'], Z[uid]['sid'], Z[uid]['lt']
        pt = await m.reply_text('Processing...')
        
        ubot = UB.get(uid)
        if not ubot:
            await pt.edit('Add bot with /setbot first')
            Z.pop(uid, None)
            return
        
        uc = await get_uclient(uid)
        if not uc and lt == 'public':
            uc = ubot
        if not uc:
            await pt.edit('Cannot access source account. Log in with /login or add a valid session.')
            Z.pop(uid, None)
            return
            
        if is_user_active(uid):
            await pt.edit('Active task exists. Use /stop first.')
            Z.pop(uid, None)
            return

        if not maintenance.begin_work(('copy', uid)):
            await pt.edit('An update or copy is running. Please try again later.')
            Z.pop(uid, None)
            return
        try:
            msg = await get_msg(ubot, uc, i, s, lt)
            if msg:
                exact_file = getattr(m, 'reply_to_message', None)
                if exact_file is None and getattr(m, 'reply_to_message_id', None):
                    await pt.edit('The replied-to message is unavailable. Forward the file here and try again.')
                    return
                options = {} if exact_file is None else {'exact_file': exact_file}
                res = await process_msg(ubot, uc, msg, str(m.chat.id), lt, uid, i, **options)
                await pt.edit(f'1/1: {res}')
            else:
                await pt.edit('Message not found or source account has no access.')
        except Exception as e:
            await pt.edit(f'Error: {str(e)[:50]}')
        finally:
            maintenance.end_work(('copy', uid))
            Z.pop(uid, None)

    elif s == 'count':
        if not m.text.isdigit():
            await m.reply_text('Enter a valid number.')
            return
        await run_batch(c, m, uid, int(m.text))


async def report_batch(message, run):
    if not run:
        await message.reply_text('No saved batch.')
        return
    results = run['results']
    counts = {state: sum(result['state'] == state for result in results.values())
              for state in ('published', 'already published', 'failed', 'unknown')}
    summary = ('Batch: ' + ', '.join(f'{count} {state}' for state, count in counts.items()) +
               ('' if run.get('finished') else ' (incomplete)'))
    lines = [f"{mid}: {result['state']} — {result['detail']}"
             for mid, result in sorted(results.items(), key=lambda pair: int(pair[0]))]
    details = '\n'.join(lines)
    if len(details) <= 3000:
        await message.reply_text(summary + ('\n' + details if details else ''), parse_mode=enums.ParseMode.DISABLED)
    else:
        await message.reply_text(summary, parse_mode=enums.ParseMode.DISABLED)
        report = BytesIO(details.encode())
        report.name = 'batch-results.txt'
        await message.reply_document(report)


async def run_batch(c, m, uid, count, *, resume=None):
    maxlimit = (PREMIUM_LIMIT if not ENABLE_PREMIUM or await is_premium_user(uid)
                else FREEMIUM_LIMIT)
    if not 1 <= count <= maxlimit:
        Z[uid]['step'] = 'end' if 'start_link' in Z[uid] else 'start'
        await m.reply_text(f'Maximum limit is {maxlimit}. Send a positive range within this limit.')
        return
    state = Z[uid]
    i, start, kind = state['cid'], state['sid'], state['lt']
    trial = resume['trial'] if resume else state.get('trial', False)
    if trial and count < 3:
        await m.reply_text('Select a range containing 3–5 distinct posts.')
        state['step'] = 'end' if 'start_link' in state else 'start'
        return
    state['step'] = 'process'
    job = ('copy', uid)
    if not maintenance.begin_work(job):
        Z.pop(uid, None)
        await m.reply_text('A copy or update is running.')
        return
    cancelled = lambda: maintenance.is_cancelled(job)
    try:
        source, sender = await get_uclient(uid), UB.get(uid)
        if not source or not sender:
            raise CopyError('Configure /login and /setbot first.')
        peer = int(i) if str(i).lstrip('-').isdigit() else i
        try:
            source_chat = await source.get_chat(peer)
        except PeerIdInvalid:
            async for _ in source.get_dialogs():
                if cancelled():
                    return
            source_chat = await source.get_chat(peer)
        channel = source_chat.id
        if getattr(source_chat, 'has_protected_content', False):
            raise CopyError('Source channel does not allow copying.')
        if str(i).lstrip('-').isdigit() and channel != int(i):
            raise CopyError('Source channel does not match the requested link.')
        if getattr(source_chat, 'type', None) not in (enums.ChatType.CHANNEL, enums.ChatType.SUPERGROUP, enums.ChatType.GROUP):
            raise CopyError('Use a source channel or group post link.')
        dest_setting = await get_user_data_key(uid, 'chat_id', None)
        if not dest_setting:
            raise CopyError('Set the destination channel in /settings.')
        destination, topic = parse_destination(dest_setting, m.chat.id)
        settings = await get_user_data_key(uid, 'file_sharing_bots', None) or {}
        target = settings.get('active')
        db = settings.get('bots', {}).get(target)
        if not target or not isinstance(db, int) or db >= 0:
            raise CopyError('Select a FileBot with a valid DB channel.')
        if len({channel, destination, db}) != 3:
            raise CopyError('Source, destination and FileBot DB must be different chats.')
        scope = [channel, destination, topic, target, db, (await source.get_me()).id,
                 (await sender.get_me()).id]
        if resume and resume['scope'] != scope:
            raise CopyError('Restore the saved batch accounts, FileBot and destination before retrying.')
        if not trial and not await batch_progress.approved(uid, scope):
            raise CopyError('Full batch locked. Run /batch trial and verify its 3–5 posts first.')
        progress = batch_progress.Progress(uid, channel, destination, topic)
        entries = []
        seen = set()
        for mid in range(start, start + count):
            if cancelled():
                return
            item = await get_msg(sender, source, channel, mid, kind)
            if not item or item.id != mid or getattr(getattr(item, 'chat', None), 'id', None) != channel:
                entries.append((mid, None, None, 'Source message missing, inaccessible or from a different channel.'))
                continue
            key = progress.key(item)
            if key in seen:
                continue
            seen.add(key)
            entries.append((mid, item, key, None))
        if trial and not 3 <= len(entries) <= 5:
            raise CopyError('Trial needs a range of 3–5 accessible posts, counting each album once.')

        run = resume or {'scope': scope, 'input_channel': i, 'start': start, 'kind': kind,
                         'count': count, 'trial': trial, 'results': {}}
        run['finished'] = False
        await batch_progress.save_run(uid, run)
        await m.reply_text('Processing batch...')
        for mid, item, key, error in entries:
            if cancelled():
                break
            old = run['results'].get(str(mid), {})
            if old.get('state') == 'unknown':
                break
            if old.get('state') in ('published', 'already published'):
                continue
            result = {'state': 'failed', 'detail': error}
            send_started = False
            link = None
            if item:
                try:
                    previous = await progress.previous(key)
                    if previous and previous['state'] == 'published':
                        usable = previous.get('scope') == scope
                        result = {'state': 'published' if usable and resume else 'already published',
                                  'detail': f"Destination IDs: {previous['destination_ids']}",
                                  'link': previous.get('link') if usable else None}
                    elif previous:
                        result = {'state': 'unknown', 'detail': 'Check the destination; automatic retry is blocked.'}
                    else:
                        album = await _get_album(source, item) if getattr(item, 'media_group_id', None) else [item]
                        source_ids = [part.id for part in album]
                        if trial and (source_ids[0] < start or source_ids[-1] >= start + count):
                            raise CopyError('Include the complete album in the trial range.')

                        async def transform(_):
                            nonlocal link
                            anchor, link = await prepare_media(source, album, channel, target, db, cancelled)
                            return format_post_link(album, anchor, link)

                        async def before_send():
                            nonlocal send_started
                            await progress.claim(key, source_ids)
                            send_started = True

                        async def after_send(messages):
                            ids = [getattr(part, 'id', None) for part in messages]
                            if (len(ids) != len(source_ids) or len(set(ids)) != len(ids) or
                                    any(not mid or getattr(getattr(part, 'chat', None), 'id', None) != destination
                                        for mid, part in zip(ids, messages))):
                                raise CopyError('Destination receipt is incomplete.')
                            await progress.published(key, ids, link, scope)

                        await copy_post(source, sender, item, destination, topic, large_sender=Y,
                                        resolved_album=album, cancelled=cancelled, transform=transform,
                                        preprocess=lambda posts: format_post_link(posts, 0, ''),
                                        before_send=before_send, after_send=after_send)
                        published = await progress.previous(key)
                        result = {'state': 'published',
                                  'detail': f"Destination IDs: {published['destination_ids']}", 'link': link}
                except Exception as exc:
                    if send_started:
                        result = {'state': 'unknown', 'detail': 'Check the destination; automatic retry is blocked.'}
                    else:
                        result = {'state': 'failed', 'detail': str(exc) if isinstance(exc, CopyError) else type(exc).__name__}
            run['results'][str(mid)] = result
            await batch_progress.save_result(uid, mid, result)
            if result['state'] == 'unknown':
                break
        else:
            run['finished'] = True
        await batch_progress.save_run(uid, run)
        await report_batch(m, run)
        if trial and run['finished'] and all(r['state'] == 'published' for r in run['results'].values()):
            await m.reply_text('Compare the destination media and FileBot downloads with the originals. If all match, send /batch verify.')
    except CopyError as exc:
        await m.reply_text(str(exc), parse_mode=enums.ParseMode.DISABLED)
    except Exception as exc:
        await m.reply_text(f'Batch stopped ({type(exc).__name__}). Check /batch status before retrying.')
    finally:
        maintenance.end_work(job)
        Z.pop(uid, None)
