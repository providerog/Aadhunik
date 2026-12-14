import importlib.util
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch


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


if __name__ == '__main__':
    unittest.main()
