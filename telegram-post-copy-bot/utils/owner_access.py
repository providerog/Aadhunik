"""Install owner-only guards before either Telegram client starts."""

import asyncio

from pyrogram import StopPropagation as PyrogramStopPropagation
from pyrogram.handlers import CallbackQueryHandler, MessageHandler, PreCheckoutQueryHandler
from telethon import events
from utils import maintenance


async def install_owner_guards(app, client, owner_ids):
    """Stop non-owner interactions before any bot plugin receives them."""
    owners = frozenset(owner_ids)
    if not owners or any(not isinstance(owner, int) or owner <= 0 for owner in owners):
        raise RuntimeError("Set OWNER_ID to one or more positive Telegram user IDs before starting the bot.")

    def allowed(user):
        return getattr(user, "id", None) in owners

    async def guard_message(_, message):
        # A payment may have completed before access was changed. Let the
        # existing payment handler settle it even if the payer is not an owner.
        if getattr(message, "successful_payment", None):
            return
        if not allowed(getattr(message, "from_user", None)):
            raise PyrogramStopPropagation
        if maintenance.is_updating():
            try:
                await message.reply_text("Update in progress. Please wait.")
            finally:
                raise PyrogramStopPropagation

    async def guard_callback(_, query):
        if not allowed(getattr(query, "from_user", None)):
            raise PyrogramStopPropagation
        if maintenance.is_updating():
            try:
                await query.answer("Update in progress. Please wait.")
            finally:
                raise PyrogramStopPropagation

    async def guard_checkout(_, query):
        if not allowed(getattr(query, "from_user", None)) or maintenance.is_updating():
            try:
                await query.answer(success=False, error="Checkout is unavailable.")
            finally:
                raise PyrogramStopPropagation

    async def guard_telethon(event):
        if getattr(event, "sender_id", None) not in owners or maintenance.is_updating():
            raise events.StopPropagation

    # Telethon calls handlers in registration order. These must be installed
    # before plugins import and register their own handlers.
    client.add_event_handler(guard_telethon, events.NewMessage())
    client.add_event_handler(guard_telethon, events.CallbackQuery())

    # A negative group runs before the plugins' default group 0.
    guards = (MessageHandler(guard_message), CallbackQueryHandler(guard_callback),
              PreCheckoutQueryHandler(guard_checkout))
    for guard in guards:
        app.add_handler(guard, group=-1)

    # Pyrofork schedules handler registration on the event loop. Verify it
    # completed before starting either client so a registration failure is closed.
    await asyncio.sleep(0)
    registered = app.dispatcher.groups.get(-1, ())
    if any(guard not in registered for guard in guards):
        raise RuntimeError("Unable to install owner-only access guards.")
