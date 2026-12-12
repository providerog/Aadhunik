import asyncio
import io
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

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
            link_preview_options={"is_disabled": True},
        )

    async def test_usage_and_error(self):
        message = make_message(["bypass"])
        await bot.bypass_command(None, message)
        self.assertIn("Usage:", message.reply_text.await_args.args[0])
        message = make_message()
        with patch.object(bot, "resolve", side_effect=bot.ResolutionError("Invalid link")):
            await bot.bypass_command(None, message)
        message.status.edit_text.assert_awaited_once_with(
            "Could not resolve the link: Invalid link"
        )

    async def test_busy_resolver_rejects_request(self):
        message = make_message()
        with patch.object(bot, "resolve_slots", asyncio.Semaphore(0)):
            await bot.bypass_command(None, message)
        self.assertIn("busy", message.reply_text.await_args.args[0])

    async def test_bot_token_only_polling_routes_private_messages(self):
        with patch.dict("os.environ", {"BOT_TOKEN": "12345:synthetic"}, clear=True):
            client = bot.make_client()

        def update(update_id, chat_type, text):
            return {"update_id": update_id, "message": {
                "chat": {"type": chat_type, "id": 10}, "text": text,
            }}

        request = AsyncMock(side_effect=[
            {"username": "test_bot"},
            [update(1, "group", "/bypass " + URL),
             update(2, "private", "/bypass@test_bot " + URL)],
            {"message_id": 20}, {},
            bot.TelegramError(409),
        ])
        with patch.object(client, "request", request), patch.object(
            bot, "resolve", return_value="https://example.com/next"
        ) as resolver, self.assertRaisesRegex(bot.TelegramError, "polling conflict"):
            await client.run()

        resolver.assert_called_once_with(URL)
        self.assertEqual([call.args[0] for call in request.await_args_list],
                         ["getMe", "getUpdates", "sendMessage", "editMessageText", "getUpdates"])
        self.assertEqual(request.await_args_list[2].kwargs["chat_id"], 10)
        self.assertEqual(request.await_args_list[3].kwargs["message_id"], 20)
        self.assertEqual(request.await_args_list[-1].kwargs["offset"], 3)

    async def test_http_transport_uses_bot_token_and_keeps_errors_private(self):
        client = bot.TelegramBot("12345:synthetic")
        response = io.BytesIO(b'{"ok": true, "result": {"username": "test_bot"}}')
        response.status = 200
        with patch.object(bot.http.client, "HTTPSConnection") as connect:
            connection = connect.return_value
            connection.getresponse.side_effect = [response, Mock(status=401)]
            self.assertEqual(await client.request("getMe"), {"username": "test_bot"})
            connect.assert_called_once_with("api.telegram.org", timeout=40)
            connection.request.assert_called_once_with(
                "POST", "/bot12345:synthetic/getMe", "{}", {"Content-Type": "application/json"}
            )
            with self.assertRaises(bot.TelegramError) as rejected:
                await client.request("getMe")
            self.assertNotIn("synthetic", str(rejected.exception))
            self.assertEqual(connection.close.call_count, 2)

    async def test_dispatch_handles_start_links_and_command_recipient(self):
        client = bot.TelegramBot("12345:synthetic")
        update = {"message": {"chat": {"type": "private", "id": 10}}}
        with patch.object(client, "request", AsyncMock(return_value={"message_id": 20})) as request:
            update["message"]["text"] = "/start"
            await client.dispatch(update, "test_bot")
            self.assertIn("Send up to five links", request.await_args.kwargs["text"])
            update["message"]["text"] = "/bypass@other_bot " + URL
            await client.dispatch(update, "test_bot")
            self.assertEqual(request.await_count, 1)
        with patch.object(bot, "link_message", new_callable=AsyncMock) as links:
            update["message"]["text"] = URL + "\nhttps://example.com/second"
            await client.dispatch(update, "test_bot")
            links.assert_awaited_once()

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
            with self.assertRaisesRegex(ValueError, "BOT_TOKEN"):
                bot.make_client()


if __name__ == "__main__":
    unittest.main()
