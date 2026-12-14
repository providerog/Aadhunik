"""Owner confirmation for source-bot media with uncertain attribution."""

import asyncio
import secrets
from dataclasses import dataclass, field

from pyrogram import enums
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from utils.post_copy import CopyError, media_type


MAX_CANDIDATES = 30
_pending = {}


@dataclass
class Selection:
    owner: int
    nonce: str
    candidates: list
    refresh: object
    future: object
    control: object
    source: object
    selected: set = field(default_factory=set)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def _name(item):
    kind = media_type(item)
    media = getattr(item, kind)
    filename = getattr(media, "file_name", None) or kind
    size = getattr(media, "file_size", None)
    return f"{kind}: {str(filename)[:50]}" + (f" ({size} bytes)" if size else "")


def _keyboard(selection):
    rows = []
    for index, item in enumerate(selection.candidates, 1):
        mark = "✅" if item.id in selection.selected else "⬜"
        rows.append([InlineKeyboardButton(f"{mark} {index}. {_name(item)[:52]}",
                                          callback_data=f"fs:{selection.nonce}:t:{item.id}")])
    rows.append([InlineKeyboardButton("Refresh", callback_data=f"fs:{selection.nonce}:r"),
                 InlineKeyboardButton("Confirm", callback_data=f"fs:{selection.nonce}:d"),
                 InlineKeyboardButton("Cancel", callback_data=f"fs:{selection.nonce}:c")])
    return InlineKeyboardMarkup(rows)


def cancel_selection(owner):
    selection = _pending.get(owner)
    if not selection or selection.future.done():
        return False
    selection.future.set_result(None)
    return True


async def _preview(control, source, owner, item, number):
    kind = media_type(item)
    media = getattr(item, kind)
    caption = str(getattr(item, "caption", None) or "").replace("\n", " ")[:180]
    label = f"{number}. {_name(item)} | source message {item.id}" + (f"\n{caption}" if caption else "")
    thumbs = getattr(media, "thumbs", None) or []
    if thumbs:
        try:
            thumbnail = await source.download_media(thumbs[-1].file_id, in_memory=True)
            if thumbnail:
                await control.send_photo(owner, thumbnail, caption=label, parse_mode=enums.ParseMode.DISABLED)
                return
        except Exception:
            pass
    await control.send_message(owner, label, parse_mode=enums.ParseMode.DISABLED)


async def choose_media(control, owner, source, candidates, refresh, timeout=600, context=""):
    if not candidates or len(candidates) > MAX_CANDIDATES:
        raise CopyError("Too many candidate files or none found. Check the source bot and retry.")
    if owner in _pending:
        raise CopyError("A media selection is already pending. Finish it or use /stop.")
    loop = asyncio.get_running_loop()
    selection = Selection(owner, secrets.token_hex(6), candidates, refresh, loop.create_future(), control, source)
    _pending[owner] = selection
    prompt = None
    try:
        for number, item in enumerate(candidates, 1):
            await _preview(control, source, owner, item, number)
        prompt = await control.send_message(
            owner,
            (context + "\n" if context else "") + "Select only the files for this post. Check the source bot if needed; Refresh loads later files. "
            "Confirm sends the selected files. /stop cancels.",
            reply_markup=_keyboard(selection), parse_mode=enums.ParseMode.DISABLED,
        )
        try:
            result = await asyncio.wait_for(selection.future, timeout)
        except asyncio.TimeoutError as exc:
            raise CopyError("Media selection timed out. Retry the post.") from exc
        if result is None:
            raise CopyError("Media selection cancelled.")
        return result
    finally:
        _pending.pop(owner, None)
        if prompt:
            try:
                await prompt.edit_reply_markup(None)
            except Exception:
                pass


async def selection_callback(query):
    user = getattr(getattr(query, "from_user", None), "id", None)
    chat = getattr(getattr(getattr(query, "message", None), "chat", None), "id", None)
    parts = (getattr(query, "data", "") or "").split(":")
    selection = _pending.get(user)
    if (not selection or chat != user or len(parts) < 3 or parts[0] != "fs"
            or parts[1] != selection.nonce):
        await query.answer("Selection expired or unavailable.", show_alert=True)
        return
    async with selection.lock:
        if selection.future.done():
            await query.answer("Selection already finished.")
            return
        action = parts[2]
        if action == "t" and len(parts) == 4 and parts[3].isdigit():
            message_id = int(parts[3])
            if message_id not in {item.id for item in selection.candidates}:
                await query.answer("This file is no longer available.", show_alert=True)
                return
            if message_id in selection.selected:
                selection.selected.remove(message_id)
            else:
                selection.selected.add(message_id)
        elif action == "r" and len(parts) == 3:
            try:
                updated = await selection.refresh()
                previous_ids = {item.id for item in selection.candidates}
                additions = [item for item in updated if item.id not in previous_ids]
                if len(selection.candidates) + len(additions) > MAX_CANDIDATES:
                    await query.answer("Too many files; cancel and retry.", show_alert=True)
                    return
                for index, item in enumerate(additions, len(selection.candidates) + 1):
                    await _preview(selection.control, selection.source, user, item, index)
                selection.candidates.extend(additions)
            except Exception:
                await query.answer("Could not refresh source messages.", show_alert=True)
                return
        elif action == "d" and len(parts) == 3:
            if not selection.selected:
                await query.answer("Select at least one file.", show_alert=True)
                return
            selected = [item for item in selection.candidates if item.id in selection.selected]
            selection.future.set_result(selected)
            await query.answer("Selection confirmed.")
            return
        elif action == "c" and len(parts) == 3:
            selection.future.set_result(None)
            await query.answer("Selection cancelled.")
            return
        else:
            await query.answer("Invalid selection.", show_alert=True)
            return
        await query.message.edit_reply_markup(_keyboard(selection))
        await query.answer()
