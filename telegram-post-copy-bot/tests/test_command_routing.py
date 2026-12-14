import asyncio
import importlib.util
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from pyrogram.enums import ChatType
from utils import custom_filters, maintenance


def capture_modules():
    class Handlers(dict):
        callbacks = {}
    handlers = Handlers()
    def on_message(filter):
        def register(fn):
            handlers[fn.__name__] = filter
            handlers.callbacks[fn.__name__] = fn
            return fn
        return register
    app = NS(on_message=on_message)
    util = NS(get_user_data=AsyncMock(), save_user_data=AsyncMock(), get_user_data_key=AsyncMock(),
              is_premium_user=AsyncMock(), E=lambda link:(None,None,None), save_user_session=AsyncMock(),
              remove_user_session=AsyncMock(), save_user_bot=AsyncMock(), remove_user_bot=AsyncMock())
    config = NS(API_ID=1,API_HASH='hash',LOG_GROUP=0,STRING=None,FORCE_SUB=0,
                FREEMIUM_LIMIT=0,PREMIUM_LIMIT=500,ENABLE_PREMIUM=False)
    modules = {'config':config,'utils.func':util,'shared_client':NS(app=app),
               'plugins.start':NS(subscribe=AsyncMock()), 'utils.encrypt':NS(dcs=lambda x:x,ecs=lambda x:x),
               'plugins.batch':NS(UB={},UC={})}
    with patch.dict(sys.modules,modules):
        for name in ('batch','login'):
            spec=importlib.util.spec_from_file_location('route_'+name,'plugins/'+name+'.py')
            module=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
    return handlers


class CommandRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.handlers=capture_modules()
        self.client=NS(me=NS(username='examplebot',usernames=None), loop=asyncio.get_running_loop(), executor=None)
        self.message=NS(text='/cancel',caption=None,from_user=NS(id=11),chat=NS(type=ChatType.PRIVATE))

    def tearDown(self):
        custom_filters.set_user_step(11,None)

    async def test_cancel_routes_to_batch_or_login_based_on_state(self):
        self.assertTrue(await self.handlers['cancel_cmd'](self.client,self.message))
        self.assertFalse(await self.handlers['cancel_command'](self.client,self.message))
        custom_filters.set_user_step(11,1)
        self.assertFalse(await self.handlers['cancel_cmd'](self.client,self.message))
        self.assertTrue(await self.handlers['cancel_command'](self.client,self.message))

    async def test_update_is_not_consumed_as_batch_or_login_input(self):
        self.message.text='/update'
        self.assertFalse(await self.handlers['text_handler'](self.client,self.message))
        custom_filters.set_user_step(11,1)
        self.assertFalse(await self.handlers['handle_login_steps'](self.client,self.message))

    async def test_filebot_is_not_consumed_as_batch_or_login_input(self):
        self.message.text='/filebot add @sample_bot'
        self.assertFalse(await self.handlers['text_handler'](self.client,self.message))
        custom_filters.set_user_step(11,1)
        self.assertFalse(await self.handlers['handle_login_steps'](self.client,self.message))

    async def test_queue_is_not_consumed_as_batch_or_login_input(self):
        self.message.text='/queue done'
        self.assertFalse(await self.handlers['text_handler'](self.client,self.message))
        custom_filters.set_user_step(11,1)
        self.assertFalse(await self.handlers['handle_login_steps'](self.client,self.message))

    async def test_login_and_sending_bot_cannot_change_during_queue(self):
        maintenance.begin_work(('copy', 11))
        try:
            for name in ('login_command', 'logout_command', 'set_bot_token', 'rem_bot_token'):
                request = NS(from_user=NS(id=11), text='/example', reply_text=AsyncMock(), delete=AsyncMock())
                await self.handlers.callbacks[name](self.client, request)
                self.assertIn('/stop', request.reply_text.await_args.args[0])
                request.delete.assert_not_awaited()
        finally:
            maintenance.end_work(('copy', 11))


if __name__ == '__main__':
    unittest.main()
