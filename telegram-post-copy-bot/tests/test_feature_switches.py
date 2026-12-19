import base64
import importlib.util
import os
import sys
import unittest
from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from test_batch_integration import load_batch


def load_module(name, path, modules):
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


def decorator(*args, **kwargs):
    return lambda func: func


def load_start(enabled_force=False, enabled_premium=False):
    app = NS(on_message=decorator, on_callback_query=decorator, set_bot_commands=AsyncMock())
    config = NS(LOG_GROUP=0, OWNER_ID=[3], FORCE_SUB=-1001,
                ENABLE_FORCE_SUB=enabled_force, ENABLE_PREMIUM=enabled_premium)
    return load_module('switch_start', 'plugins/start.py', {'config': config, 'shared_client': NS(app=app)})


def load_premium(enabled_force=False, enabled_premium=False):
    app = NS(on_message=decorator, get_messages=AsyncMock(return_value=NS(photo=NS(file_id='photo'))))
    client = NS(on=decorator)
    values = {'a1':'source', 'a2':'123', 'a3':'get_messages', 'a4':'reply_photo', 'a5':'start',
              'a7':'Welcome', 'a8':'Join Channel', 'a9':'Get Premium', 'a10':'x', 'a11':'y'}
    util = NS(add_premium_user=AsyncMock(), is_private_chat=AsyncMock(return_value=True),
              **{k:base64.b64encode(v.encode()).decode() for k,v in values.items()})
    config = NS(OWNER_ID=[3], JOIN_LINK='https://t.me/channel', ADMIN_CONTACT='https://t.me/contact',
                ENABLE_FORCE_SUB=enabled_force, ENABLE_PREMIUM=enabled_premium)
    modules = {'config':config, 'utils.func':util, 'shared_client':NS(client=client, app=app),
               'telethon':NS(events=NS(NewMessage=lambda *a, **k: None)),
               'plugins.start':NS(subscribe=AsyncMock())}
    return load_module('switch_premium','plugins/premium.py',modules)


def load_pay(enabled=False):
    app = NS(on_message=decorator, on_callback_query=decorator, on_pre_checkout_query=decorator)
    config = NS(P0={'d':{'l':'Daily','du':1,'u':'days','s':1}}, OWNER_ID=[], ENABLE_PREMIUM=enabled)
    util = NS(add_premium_user=AsyncMock(return_value=(True, datetime(2030,1,1))))
    module = load_module('switch_pay','plugins/pay.py', {'config':config, 'shared_client':NS(app=app), 'utils.func':util})
    return module, util


class ConfigurationTests(unittest.TestCase):
    def test_switches_default_off_and_can_be_enabled(self):
        with patch.dict(os.environ, {'FORCE_SUB':'-1001'}, clear=True):
            module = load_module('config_defaults', 'config.py', {'dotenv':NS(load_dotenv=lambda:None)})
            self.assertFalse(module.ENABLE_FORCE_SUB)
            self.assertFalse(module.ENABLE_PREMIUM)
        with patch.dict(os.environ, {'ENABLE_FORCE_SUB':'true','ENABLE_PREMIUM':'true'}, clear=True):
            module = load_module('config_enabled', 'config.py', {'dotenv':NS(load_dotenv=lambda:None)})
            self.assertTrue(module.ENABLE_FORCE_SUB)
            self.assertTrue(module.ENABLE_PREMIUM)


class FeatureSwitchTests(unittest.IsolatedAsyncioTestCase):
    async def test_force_join_disabled_by_default_and_enabled_works(self):
        module = load_start()
        client = NS(get_chat_member=AsyncMock(return_value=NS(status='member')))
        message = NS(from_user=NS(id=3))
        await module.subscribe(client, message)
        client.get_chat_member.assert_not_awaited()
        module.ENABLE_FORCE_SUB = True
        await module.subscribe(client, message)
        client.get_chat_member.assert_awaited_once_with(-1001, 3)

    async def test_welcome_buttons_follow_each_switch(self):
        for force, premium, expected in [(False,False,[]),(True,False,['Join Channel']),
                                         (False,True,['Get Premium']),(True,True,['Join Channel','Get Premium'])]:
            with self.subTest(force=force, premium=premium):
                module = load_premium(force, premium)
                message = NS(reply_photo=AsyncMock())
                await module.start_handler(NS(), message)
                keyboard = message.reply_photo.await_args.kwargs['reply_markup']
                actual = [button.text for row in keyboard.inline_keyboard for button in row]
                self.assertEqual(actual[:6], ['📥 Single', '📚 Batch', '🗂 Queue', '🤖 File Bots', '⚙️ Setup', '📖 Help'])
                self.assertEqual(actual[6:], expected)

    async def test_welcome_falls_back_to_text_if_banner_is_unavailable(self):
        module = load_premium()
        module.app.get_messages.side_effect = RuntimeError('image unavailable')
        message = NS(reply_photo=AsyncMock(), reply_text=AsyncMock())
        await module.start_handler(NS(), message)
        message.reply_photo.assert_not_awaited()
        self.assertIn('𝐏𝐨𝐬𝐭', message.reply_text.await_args.args[0])
        self.assertIsNotNone(message.reply_text.await_args.kwargs['reply_markup'])

    async def test_no_premium_commands_in_menu_or_help_when_disabled(self):
        module = load_start()
        msg = NS(from_user=NS(id=3), reply=AsyncMock(), delete=AsyncMock())
        await module.set(None,msg)
        commands = [item.command for item in module.app.set_bot_commands.await_args.args[0]]
        self.assertIn('single',commands)
        self.assertNotIn('plan',commands)
        self.assertNotIn('add',commands)
        await module.send_or_edit_help_page(None,msg,0)
        self.assertNotIn('premium',msg.reply.await_args.args[0].lower())
        module.ENABLE_PREMIUM = True
        await module.set(None,msg)
        self.assertIn('plan',[item.command for item in module.app.set_bot_commands.await_args.args[0]])

    async def test_menu_includes_current_commands_and_help_explains_queue(self):
        module = load_start()
        message = NS(from_user=NS(id=3), reply=AsyncMock(), delete=AsyncMock())
        await module.set(None, message)
        commands = module.app.set_bot_commands.await_args.args[0]
        names = [command.command for command in commands]
        for name in ('single', 'batch', 'queue', 'filebot', 'settings', 'update', 'set', 'stop', 'help'):
            self.assertIn(name, names)
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(3 <= len(command.description) <= 256 for command in commands))
        await module.send_or_edit_help_page(None, message, 0)
        help_text = message.reply.await_args.args[0]
        for name in ('/queue done', '/queue status', '/queue retry', '/queue skip', '/filebot add',
                     '/update', '/logout', '/rembot', '/status', '/cancel', '/help'):
            self.assertIn(name, help_text)

    async def test_menu_refresh_is_owner_only_and_reports_failure(self):
        module = load_start()
        stranger = NS(from_user=NS(id=4), reply=AsyncMock())
        await module.set(None, stranger)
        module.app.set_bot_commands.assert_not_awaited()
        owner = NS(from_user=NS(id=3), reply=AsyncMock())
        module.app.set_bot_commands.side_effect = RuntimeError('private detail')
        await module.set(None, owner)
        self.assertIn('/set', owner.reply.await_args.args[0])
        self.assertNotIn('private detail', owner.reply.await_args.args[0])

    async def test_premium_help_still_includes_current_queue_commands(self):
        module = load_start(enabled_premium=True)
        message = NS(reply=AsyncMock(), delete=AsyncMock())
        await module.send_or_edit_help_page(None, message, 0)
        self.assertIn('/queue done', message.reply.await_args.args[0])
        self.assertIn('/add', message.reply.await_args.args[0])

    async def test_disabled_premium_does_not_block_copy_even_if_freemium_is_zero(self):
        module = load_batch()
        module.FREEMIUM_LIMIT = 0
        module.ENABLE_PREMIUM = False
        module.get_ubot = AsyncMock(return_value=NS())
        module.sub = AsyncMock(return_value=None)
        status = NS(edit=AsyncMock())
        msg = NS(from_user=NS(id=3), command=['single'], reply_text=AsyncMock(return_value=status))
        await module.process_cmd(None,msg)
        self.assertEqual(module.Z[3]['step'],'start_single')
        module.is_premium_user.assert_not_awaited()
        module.ENABLE_PREMIUM = True
        module.Z.clear()
        await module.process_cmd(None,msg)
        self.assertNotIn(3,module.Z)
        self.assertIn('subscription', msg.reply_text.await_args.args[0])

    async def test_disabled_batch_uses_batch_limit_even_if_freemium_zero(self):
        module=load_batch()
        module.ENABLE_PREMIUM=False
        module.FREEMIUM_LIMIT=0
        module.PREMIUM_LIMIT=10
        module.Z[3]={'step':'count','cid':-10055,'sid':10,'lt':'private'}
        module.get_ubot=AsyncMock(return_value=NS())
        module.get_uclient=AsyncMock(return_value=None)
        msg=NS(from_user=NS(id=3), chat=NS(id=3), text='2',reply_text=AsyncMock(return_value=NS(edit=AsyncMock())))
        await module.text_handler(None,msg)
        self.assertEqual(msg.reply_text.await_args.args[0], 'Configure /login and /setbot first.')
        module.is_premium_user.assert_not_awaited()

    async def test_disabled_purchase_rejects_new_payments_but_accepts_completed(self):
        module, util=load_pay()
        msg=NS(reply_text=AsyncMock())
        await module.p(None,msg)
        self.assertIn('disabled',msg.reply_text.await_args.args[0])
        q=NS(answer=AsyncMock(), data='p_d')
        await module.i(NS(send_invoice=AsyncMock()),q)
        self.assertTrue(q.answer.await_args.kwargs['show_alert'])
        await module.pc(None,q)
        q.answer.assert_awaited_with(success=False,error='Premium purchases are currently disabled.')
        module.ENABLE_PREMIUM=True
        await module.pc(None,q)
        q.answer.assert_awaited_with(success=True)
        module.ENABLE_PREMIUM=False
        module.OWNER_ID=[9]
        client=NS(send_message=AsyncMock())
        payment=NS(invoice_payload='d_3',total_amount=1,telegram_payment_charge_id='synthetic')
        paid_msg=NS(from_user=NS(id=3),successful_payment=payment,reply_text=AsyncMock())
        await module.sp(client,paid_msg)
        client.send_message.assert_awaited_once()
        self.assertEqual(client.send_message.await_args.args[0],9)
        util.add_premium_user.assert_awaited_once_with(3,1,'days')
        self.assertIn('Paid!',paid_msg.reply_text.await_args.args[0])

    async def test_disabled_admin_add_does_not_modify_premium(self):
        module=load_premium()
        event=NS(respond=AsyncMock())
        await module.add_premium_handler(event)
        module.add_premium_user.assert_not_awaited()
        self.assertIn('disabled',event.respond.await_args.args[0])

if __name__ == '__main__':
    unittest.main()
