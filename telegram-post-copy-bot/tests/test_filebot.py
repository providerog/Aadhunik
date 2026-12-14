import importlib.util
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from utils import maintenance


def load_filebot():
    data = {}

    async def get(user_id, key, default=None):
        return data.get((user_id, key), default)

    async def save(user_id, key, value):
        data[(user_id, key)] = value

    app = NS(on_message=lambda *a, **kw: lambda function: function,
             on_callback_query=lambda *a, **kw: lambda function: function)
    modules = {'config': NS(OWNER_ID=[11]), 'shared_client': NS(app=app),
               'utils.func': NS(get_user_data_key=AsyncMock(side_effect=get),
                                save_user_data=AsyncMock(side_effect=save))}
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('filebot_under_test', 'plugins/filebot.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module, data


def message(uid, *arguments):
    return NS(from_user=NS(id=uid) if uid else None,
              command=['filebot', *arguments], reply_text=AsyncMock())


class FileBotTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.plugin, self.data = load_filebot()

    async def test_only_owner_can_read_or_change_settings(self):
        for uid in (12, None):
            request = message(uid, 'add', '@sample_bot')
            await self.plugin.filebot_command(None, request)
            request.reply_text.assert_not_awaited()
        self.assertFalse(self.data)

    async def test_add_select_list_disable_and_remove(self):
        async def command(*args):
            request = message(11, *args)
            await self.plugin.filebot_command(None, request)
            return request.reply_text.await_args.args[0]

        self.assertIn('selected', (await command('add', '@First_Bot', '-100123')).lower())
        await command('add', 'second_bot', '-100456')
        setting = self.data[(11, self.plugin.SETTING)]
        self.assertEqual(setting, {'bots': {'first_bot': -100123, 'second_bot': -100456}, 'active': 'first_bot'})
        await command('use', '@SECOND_bot')
        self.assertEqual(self.data[(11, self.plugin.SETTING)]['active'], 'second_bot')
        self.assertIn('@second_bot: -100456 (selected)', await command('list'))
        await command('off')
        self.assertIsNone(self.data[(11, self.plugin.SETTING)]['active'])
        await command('use', 'first_bot')
        await command('remove', 'first_bot')
        self.assertEqual(self.data[(11, self.plugin.SETTING)], {'bots': {'second_bot': -100456}, 'active': None})

    async def test_invalid_and_unknown_bots_cannot_change_configuration(self):
        for args in (('add', 'not-a-bot', '-100123'), ('add', 'https://t.me/example_bot', '-100123'),
                     ('add', '@example_bot', '123'), ('add', '@example_bot'),
                     ('use', 'sample_bot'), ('remove', 'sample_bot'), ('bogus',)):
            with self.subTest(args=args):
                request = message(11, *args)
                await self.plugin.filebot_command(None, request)
                self.assertTrue(request.reply_text.await_count)
                self.assertFalse(self.data)

    async def test_configuration_cannot_change_during_copy(self):
        self.assertTrue(maintenance.begin_work(('copy', 11)))
        try:
            request = message(11, 'add', '@sample_bot', '-100123')
            await self.plugin.filebot_command(None, request)
            self.assertIn('/stop', request.reply_text.await_args.args[0])
            self.assertFalse(self.data)
        finally:
            maintenance.end_work(('copy', 11))


if __name__ == '__main__':
    unittest.main()
