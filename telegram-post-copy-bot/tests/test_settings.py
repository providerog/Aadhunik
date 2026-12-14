import asyncio
import importlib.util
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
from utils import maintenance


def load_settings():
    handler = NS(on=lambda *args, **kwargs: lambda function: function)
    events = NS(NewMessage=lambda *args, **kwargs: None, CallbackQuery=lambda *args, **kwargs: None)
    db = NS(update_one=AsyncMock(return_value=NS(modified_count=1)))
    store = AsyncMock()
    modules = {'telethon': NS(events=events, Button=NS()), 'shared_client': NS(client=handler),
               'config': NS(OWNER_ID=[]),
               'utils.func': NS(get_user_data_key=AsyncMock(), save_user_data=store, users_collection=db),
               'utils.encrypt': NS(ecs=lambda value: 'encrypted-value')}
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('settings_under_test', 'plugins/settings.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module, store


class SettingsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings, self.store = load_settings()

    async def test_session_is_encrypted_and_old_client_disconnected(self):
        old = NS(stop=AsyncMock())
        batch = NS(UC={3: old})
        event = NS(text=' session ', respond=AsyncMock())
        with patch.dict(sys.modules, {'plugins.batch': batch}):
            await self.settings.handle_addsession(event, 3)
        self.store.assert_awaited_once_with(3, 'session_string', 'encrypted-value')
        old.stop.assert_awaited_once()
        self.assertNotIn(3, batch.UC)

    async def test_invalid_destination_is_not_saved(self):
        event = NS(text='abc', respond=AsyncMock())
        await self.settings.handle_setchat(event, 3)
        self.store.assert_not_awaited()
        self.assertIn('Invalid destination', event.respond.await_args.args[0])

    async def test_settings_logout_disconnects_cached_source(self):
        old = NS(stop=AsyncMock())
        batch = NS(UC={3: old})
        event = NS(sender_id=3, data=b'logout', respond=AsyncMock())
        with patch.dict(sys.modules, {'plugins.batch': batch}):
            await self.settings.callback_query_handler(event)
        old.stop.assert_awaited_once()
        self.assertNotIn(3, batch.UC)

    async def test_settings_cannot_change_during_a_copy(self):
        maintenance.begin_work(('copy', 3))
        event = NS(sender_id=3, data=b'setchat', respond=AsyncMock())
        try:
            await self.settings.callback_query_handler(event)
            self.assertIn('/stop', event.respond.await_args.args[0])
            self.assertNotIn(3, self.settings.active_conversations)
        finally:
            maintenance.end_work(('copy', 3))

    async def test_conversation_is_registered_before_prompt_and_cancel_is_not_undone(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def respond(*args):
            entered.set()
            await release.wait()
            return NS(id=5)
        event = NS(respond=respond)
        task = asyncio.create_task(self.settings.start_conversation(event, 3, 'setchat', 'prompt'))
        await asyncio.wait_for(entered.wait(), 1)
        self.assertIn(3, self.settings.active_conversations)
        self.settings.active_conversations.pop(3)
        release.set()
        await task
        self.assertNotIn(3, self.settings.active_conversations)

    async def test_cancelled_prompt_does_not_leave_settings_conversation(self):
        entered = asyncio.Event()
        async def respond(*args):
            entered.set()
            await asyncio.Event().wait()
        task = asyncio.create_task(self.settings.start_conversation(NS(respond=respond), 3, 'setchat', 'prompt'))
        await asyncio.wait_for(entered.wait(), 1)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.assertNotIn(3, self.settings.active_conversations)


if __name__ == '__main__':
    unittest.main()
