import importlib.util
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from pyrogram import enums, raw
from pyrogram.parser.html import HTML

from utils.bot_ui import HELP, SETUP, WELCOME, dashboard_keyboard, queue_keyboard
from test_batch_integration import load_batch


def load_dashboard():
    app = NS(on_callback_query=lambda *args, **kwargs: lambda function: function)
    with patch.dict(sys.modules, {'config': NS(OWNER_ID=[7]), 'shared_client': NS(app=app)}):
        spec = importlib.util.spec_from_file_location('dashboard_under_test', 'plugins/dashboard.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def query(action, owner=7, chat=7):
    return NS(data=f'dash:{action}', from_user=NS(id=owner), answer=AsyncMock(),
              message=NS(chat=NS(id=chat), reply_text=AsyncMock()))


class DashboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_html_cards_generate_real_quote_and_bold_entities(self):
        for card in (WELCOME, HELP, SETUP):
            with self.subTest(card=card):
                parsed = await HTML(None).parse(card)
                quote = next(entity for entity in parsed['entities']
                             if isinstance(entity, raw.types.MessageEntityBlockquote))
                encoded = parsed['message'].encode('utf-16-le')
                quoted = encoded[quote.offset * 2:(quote.offset + quote.length) * 2].decode('utf-16-le')
                self.assertTrue(quoted.strip())
                self.assertTrue(any(isinstance(entity, raw.types.MessageEntityBold)
                                    for entity in parsed['entities']))

    async def test_dashboard_buttons_route_to_existing_owner_commands(self):
        dashboard = load_dashboard()
        handlers = {'single': ('plugins.batch', 'process_cmd'),
                    'batch': ('plugins.batch', 'process_cmd'),
                    'queue': ('plugins.queue', 'queue_command'),
                    'filebots': ('plugins.filebot', 'filebot_command')}
        for action, (module_name, name) in handlers.items():
            with self.subTest(action=action):
                handler = AsyncMock()
                event = query(action)
                with patch.dict(sys.modules, {module_name: NS(**{name: handler})}):
                    await dashboard.dashboard_callback(NS(), event)
                handler.assert_awaited_once()
                request = handler.await_args.args[1]
                self.assertEqual(request.command, ['filebot', 'list'] if action == 'filebots' else [action])
                self.assertEqual(request.from_user.id, 7)
                event.answer.assert_awaited_once()

    async def test_dashboard_checks_owner_and_private_chat(self):
        dashboard = load_dashboard()
        for event in (query('help', owner=8), query('help', chat=-100123)):
            with self.subTest(event=event):
                await dashboard.dashboard_callback(None, event)
                event.message.reply_text.assert_not_awaited()
                self.assertTrue(event.answer.await_args.kwargs['show_alert'])

    async def test_single_button_starts_the_existing_single_post_flow(self):
        dashboard, batch = load_dashboard(), load_batch()
        batch.sub = AsyncMock(return_value=None)
        batch.get_ubot = AsyncMock(return_value=NS())
        status = NS(edit=AsyncMock())
        event = query('single')
        event.message.reply_text.return_value = status
        try:
            with patch.dict(sys.modules, {'plugins.batch': batch}):
                await dashboard.dashboard_callback(None, event)
            self.assertEqual(batch.Z[7]['step'], 'start_single')
            status.edit.assert_awaited_once_with('Send the post link to process.')
        finally:
            batch.Z.pop(7, None)

    async def test_help_and_setup_show_working_inline_menu(self):
        dashboard = load_dashboard()
        for action, expected in [('help', HELP), ('setup', SETUP)]:
            event = query(action)
            await dashboard.dashboard_callback(None, event)
            args, kwargs = event.message.reply_text.await_args
            self.assertEqual(args[0], expected)
            self.assertEqual(kwargs['parse_mode'], enums.ParseMode.HTML)
            self.assertEqual(len(kwargs['reply_markup'].inline_keyboard), 3)

    def test_inline_callback_values_fit_telegram_limit(self):
        for keyboard in (dashboard_keyboard(), queue_keyboard(), queue_keyboard(paused=True)):
            for row in keyboard.inline_keyboard:
                for button in row:
                    self.assertLessEqual(len(button.callback_data.encode('utf-8')), 64)


if __name__ == '__main__':
    unittest.main()
