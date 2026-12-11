import asyncio
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from pyrogram.enums import ChatType, ParseMode
from pyrogram.types import Chat, Message
import bot

URL = "https://links.apps.mistral.run/redirect/test123"


def make_message(command=None):
    status = SimpleNamespace(edit_text=AsyncMock())
    return SimpleNamespace(command=command or ["bypass", URL],
                           reply_text=AsyncMock(return_value=status), status=status)


class BotTests(unittest.IsolatedAsyncioTestCase):
    async def test_success_runs_resolver_off_event_loop_and_disables_html(self):
        message = make_message()
        event_loop_thread = threading.get_ident()
        def resolver(url):
            self.assertEqual(url, URL)
            self.assertNotEqual(threading.get_ident(), event_loop_thread)
            return "https://example.com/?x=<tag>&y=1"
        with patch.object(bot, "resolve", side_effect=resolver):
            await bot.bypass_command(None, message)
        message.status.edit_text.assert_awaited_once_with(
            "Next link (it may have another verification step):\nhttps://example.com/?x=<tag>&y=1",
            parse_mode=ParseMode.DISABLED, disable_web_page_preview=True,
        )

    async def test_usage_and_error(self):
        message = make_message(["bypass"])
        await bot.bypass_command(None, message)
        self.assertIn("Usage:", message.reply_text.await_args.args[0])
        message = make_message()
        with patch.object(bot, "resolve", side_effect=bot.ResolutionError("Invalid link")):
            await bot.bypass_command(None, message)
        message.status.edit_text.assert_awaited_once_with(
            "Could not resolve the link: Invalid link", parse_mode=ParseMode.DISABLED
        )

    async def test_busy_resolver_rejects_request(self):
        message = make_message()
        with patch.object(bot, "resolve_slots", asyncio.Semaphore(0)):
            await bot.bypass_command(None, message)
        self.assertIn("busy", message.reply_text.await_args.args[0])

    async def test_registration_routes_private_commands(self):
        with patch.dict("os.environ", {"API_ID": "12345", "API_HASH": "synthetic", "BOT_TOKEN": "12345:synthetic"}, clear=True):
            with patch.object(bot.Client, "add_handler", autospec=True) as register:
                client = bot.make_client()
        self.assertEqual(register.call_count, 3)
        handler = register.call_args_list[1].args[1]
        self.assertIs(handler.original_callback, bot.bypass_command)
        client.me = SimpleNamespace(username="test_bot", usernames=[])
        message = SimpleNamespace(text="/bypass " + URL, caption=None,
                                  chat=SimpleNamespace(type=ChatType.PRIVATE), command=None)
        self.assertTrue(await handler.filters(client, message))
        self.assertEqual(message.command, ["bypass", URL])
        message.chat.type = ChatType.GROUP
        self.assertFalse(await handler.filters(client, message))

        link_handler = register.call_args_list[2].args[1]
        self.assertIs(link_handler.original_callback, bot.link_message)
        message = Message(id=1, text=URL, chat=Chat(id=1, type=ChatType.PRIVATE))
        self.assertTrue(await link_handler.filters(client, message))
        message.chat.type = ChatType.GROUP
        self.assertFalse(await link_handler.filters(client, message))
        message.chat.type = ChatType.PRIVATE
        message.text = "\n".join([URL, "https://link.example/one", "https://link.example/two", "http://link.example/three"])
        self.assertTrue(await link_handler.filters(client, message))

    async def test_direct_link_uses_resolver(self):
        message = make_message()
        message.text = URL
        with patch.object(bot, "resolve", return_value="https://example.com/next") as resolve:
            await bot.link_message(None, message)
        resolve.assert_called_once_with(URL)
        self.assertIn("https://example.com/next", message.status.edit_text.await_args.args[0])

    async def test_multiple_links_and_limit(self):
        links = [URL, "https://example.com/one", "https://example.com/two", "http://example.com/three"]
        message = make_message()
        message.text = "\n".join(links)
        with patch.object(bot, "resolve_message", new_callable=AsyncMock) as resolver:
            await bot.link_message(None, message)
        self.assertEqual([call.args[1] for call in resolver.await_args_list], links)

        message.text = "\n".join(links + links)
        with patch.object(bot, "resolve_message", new_callable=AsyncMock) as resolver:
            await bot.link_message(None, message)
        resolver.assert_not_awaited()
        self.assertIn("at most", message.reply_text.await_args.args[0])

    def test_missing_configuration_is_reported(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "API_ID, API_HASH and BOT_TOKEN"):
                bot.make_client()


if __name__ == "__main__":
    unittest.main()
