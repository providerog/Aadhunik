import builtins
import asyncio
import importlib.util
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch


def load_main(start_client):
    with patch.dict(sys.modules, {'shared_client': NS(start_client=start_client)}):
        spec = importlib.util.spec_from_file_location('main_under_test', 'main.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class MenuStartupTests(unittest.IsolatedAsyncioTestCase):
    async def test_menu_refresh_follows_client_and_plugin_startup(self):
        events = []
        async def started():
            events.append('client')
        async def hook():
            events.append('plugin')
        async def refresh():
            events.append('menu')
        module = load_main(AsyncMock(side_effect=started))
        modules = {'plugins.start': NS(refresh_command_menu=AsyncMock(side_effect=refresh)),
                   'plugins.queue': NS(run_queue_plugin=AsyncMock(side_effect=hook))}
        with patch.object(module.os, 'listdir', return_value=['start.py', 'queue.py']), \
             patch.object(module.importlib, 'import_module', side_effect=lambda name: modules[name]):
            await module.load_and_run_plugins()
        self.assertEqual(events, ['client', 'plugin', 'menu'])
        modules['plugins.start'].refresh_command_menu.assert_awaited_once()

    async def test_menu_failure_does_not_stop_the_bot_or_expose_details(self):
        module = load_main(AsyncMock())
        start = NS(refresh_command_menu=AsyncMock(side_effect=RuntimeError('private detail')))
        with patch.object(module.os, 'listdir', return_value=['start.py']), \
             patch.object(module.importlib, 'import_module', return_value=start), \
             patch.object(builtins, 'print') as output:
            await module.load_and_run_plugins()
        self.assertIn('/set', output.call_args.args[0])
        self.assertNotIn('private detail', output.call_args.args[0])

    async def test_menu_timeout_does_not_prevent_startup(self):
        module = load_main(AsyncMock())
        module.MENU_REFRESH_TIMEOUT = 0.01
        cancelled = asyncio.Event()
        async def hanging_refresh():
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        start = NS(refresh_command_menu=AsyncMock(side_effect=hanging_refresh))
        with patch.object(module.os, 'listdir', return_value=['start.py']), \
             patch.object(module.importlib, 'import_module', return_value=start), \
             patch.object(builtins, 'print') as output:
            await module.load_and_run_plugins()
        self.assertTrue(cancelled.is_set())
        self.assertIn('/set', output.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
