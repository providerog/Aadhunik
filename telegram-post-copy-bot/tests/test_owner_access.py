import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
import importlib.util
import sys

from pyrogram import Client, StopPropagation
from pyrogram.handlers import CallbackQueryHandler, MessageHandler, PreCheckoutQueryHandler
from telethon import TelegramClient, events
from telethon.sessions import MemorySession
from telethon.tl import types

from utils.owner_access import install_owner_guards
from utils import maintenance


class OwnerGuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = Client('owner_guard_test', api_id=12345, api_hash='a' * 32, in_memory=True)
        self.telethon = TelegramClient(MemorySession(), 12345, 'a' * 32)
        self.telethon._mb_entity_cache.set_self_user(999, True, 1)
        await install_owner_guards(self.app, self.telethon, [11, 22])

    async def asyncTearDown(self):
        maintenance.end_update()
        self.app.executor.shutdown(wait=True)

    async def dispatch_pyrogram(self, handler_type, event):
        try:
            await self.app.dispatcher._dispatch_to_handlers(None, {}, {}, event, handler_type)
        except StopPropagation:
            pass

    async def test_pyrogram_messages_allow_owners_and_block_everyone_else(self):
        handler = AsyncMock()
        self.app.add_handler(MessageHandler(handler), group=0)
        await asyncio.sleep(0)
        for user in (11, 22, 33, None):
            actor = NS(id=user, username=None) if user else None
            event = NS(from_user=actor, chat=None, id=1, successful_payment=None)
            await self.dispatch_pyrogram(MessageHandler, event)
        self.assertEqual(handler.await_count, 2)
        self.assertEqual([call.args[1].from_user.id for call in handler.await_args_list], [11, 22])

    async def test_pyrogram_callbacks_reject_nonowner(self):
        handler = AsyncMock()
        self.app.add_handler(CallbackQueryHandler(handler), group=0)
        await asyncio.sleep(0)
        for user in (11, 33):
            event = NS(from_user=NS(id=user, username=None), message=None, inline_message_id=None)
            await self.dispatch_pyrogram(CallbackQueryHandler, event)
        handler.assert_awaited_once()
        self.assertEqual(handler.await_args.args[1].from_user.id, 11)

    async def test_checkout_rejects_nonowner_and_completed_payment_is_settled(self):
        checkout = AsyncMock()
        payment = AsyncMock()
        self.app.add_handler(PreCheckoutQueryHandler(checkout), group=0)
        self.app.add_handler(MessageHandler(payment), group=0)
        await asyncio.sleep(0)
        unauthorized = NS(from_user=NS(id=33), answer=AsyncMock())
        await self.dispatch_pyrogram(PreCheckoutQueryHandler, unauthorized)
        unauthorized.answer.assert_awaited_once_with(success=False, error='Checkout is unavailable.')
        checkout.assert_not_awaited()
        owner = NS(from_user=NS(id=11), answer=AsyncMock())
        await self.dispatch_pyrogram(PreCheckoutQueryHandler, owner)
        checkout.assert_awaited_once()
        settled = NS(from_user=NS(id=33, username=None), chat=None, id=1, successful_payment=NS())
        await self.dispatch_pyrogram(MessageHandler, settled)
        payment.assert_awaited_once()

    async def test_telethon_dispatch_blocks_nonowner_messages_and_callbacks(self):
        seen_messages = []
        seen_callbacks = []
        async def on_message(event):
            seen_messages.append(event.sender_id)
        async def on_callback(event):
            seen_callbacks.append(event.sender_id)
        self.telethon.add_event_handler(on_message, events.NewMessage())
        self.telethon.add_event_handler(on_callback, events.CallbackQuery())
        for user in (11, 33):
            update = types.UpdateShortMessage(id=user, user_id=user, message='/settings', pts=1,
                                              pts_count=1, date=datetime.now(timezone.utc))
            update._entities = {}
            await self.telethon._dispatch_update(update)
            callback = types.UpdateBotCallbackQuery(query_id=user, user_id=user, peer=types.PeerUser(user),
                                                    msg_id=1, chat_instance=1, data=b'logout')
            callback._entities = {}
            await self.telethon._dispatch_update(callback)
        self.assertEqual(seen_messages, [11])
        self.assertEqual(seen_callbacks, [11])

    async def test_update_blocks_owner_messages_and_callbacks_until_finished(self):
        messages = AsyncMock()
        callbacks = AsyncMock()
        self.app.add_handler(MessageHandler(messages), group=0)
        self.app.add_handler(CallbackQueryHandler(callbacks), group=0)
        await asyncio.sleep(0)
        self.assertTrue(maintenance.begin_update())
        message = NS(from_user=NS(id=11, username=None), chat=None, id=1,
                     successful_payment=None, reply_text=AsyncMock())
        await self.dispatch_pyrogram(MessageHandler, message)
        messages.assert_not_awaited()
        message.reply_text.assert_awaited_once()
        query = NS(from_user=NS(id=11, username=None), message=None,
                   inline_message_id=None, answer=AsyncMock())
        await self.dispatch_pyrogram(CallbackQueryHandler, query)
        callbacks.assert_not_awaited()
        query.answer.assert_awaited_once()
        checkout = NS(from_user=NS(id=11), answer=AsyncMock())
        await self.dispatch_pyrogram(PreCheckoutQueryHandler, checkout)
        checkout.answer.assert_awaited_once_with(success=False, error='Checkout is unavailable.')

    async def test_checkout_failure_cannot_reach_plugin(self):
        handler = AsyncMock()
        self.app.add_handler(PreCheckoutQueryHandler(handler), group=0)
        await asyncio.sleep(0)
        query = NS(from_user=NS(id=33), answer=AsyncMock(side_effect=RuntimeError('offline')))
        await self.dispatch_pyrogram(PreCheckoutQueryHandler, query)
        handler.assert_not_awaited()

    async def test_registration_failure_is_detected(self):
        app = NS(add_handler=Mock(), dispatcher=NS(groups={}))
        client = NS(add_event_handler=Mock())
        with self.assertRaisesRegex(RuntimeError, 'guards'):
            await install_owner_guards(app, client, [11])

    async def test_missing_owner_ids_fail_before_registering(self):
        app = NS(add_handler=AsyncMock())
        client = NS(add_event_handler=AsyncMock())
        for invalid in ([], [0], [-1]):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(RuntimeError, 'OWNER_ID'):
                await install_owner_guards(app, client, invalid)
        app.add_handler.assert_not_called()
        client.add_event_handler.assert_not_called()


class StartupOrderTests(unittest.IsolatedAsyncioTestCase):
    def load_shared(self, guard):
        app = NS(start=AsyncMock())
        userbot = NS(start=AsyncMock())
        bot_client = NS(is_connected=Mock(return_value=False), start=AsyncMock())
        constructors = iter([app, userbot])
        modules = {
            'config':NS(API_ID=12345, API_HASH='hash', BOT_TOKEN='token', STRING=None, OWNER_ID=[11]),
            'telethon':NS(TelegramClient=lambda *a, **k: bot_client),
            'pyrogram':NS(Client=lambda *a, **k: next(constructors)),
            'utils.owner_access':NS(install_owner_guards=guard),
        }
        with patch.dict(sys.modules, modules):
            spec = importlib.util.spec_from_file_location('guarded_shared_client', 'shared_client.py')
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        return module, app, bot_client

    async def test_guards_installed_before_starting_clients(self):
        guard = AsyncMock()
        module, app, bot_client = self.load_shared(guard)
        async def start_telethon(**kwargs):
            guard.assert_awaited_once_with(app, bot_client, [11])
        bot_client.start.side_effect = start_telethon
        await module.start_client()
        bot_client.start.assert_awaited_once()
        app.start.assert_awaited_once()

    async def test_failed_guard_install_prevents_client_start(self):
        guard = AsyncMock(side_effect=RuntimeError('guard error'))
        module, app, bot_client = self.load_shared(guard)
        with self.assertRaisesRegex(RuntimeError, 'guard error'):
            await module.start_client()
        bot_client.start.assert_not_awaited()
        app.start.assert_not_awaited()


if __name__ == '__main__':
    unittest.main()
