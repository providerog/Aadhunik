import asyncio
import importlib.util
import os
import subprocess
import tempfile
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from utils import maintenance
from utils.updater import UpdateResult


def load_update(result):
    app = NS(on_message=lambda *a, **k: lambda fn: fn, send_message=AsyncMock(),
             is_connected=True, storage=NS(save=AsyncMock()))
    telethon_client = NS(session=NS(save=Mock()))
    userbot = NS(is_connected=False)
    checkout = Mock(return_value=result)
    steps = {}
    conversations = {}
    modules = {
        'config':NS(OWNER_ID=[11]),
        'shared_client':NS(app=app, client=telethon_client, userbot=userbot),
        'plugins.batch':NS(UB={}, UC={}),
        'plugins.settings':NS(active_conversations=conversations),
        'utils.custom_filters':NS(user_steps=steps),
        'utils.updater':NS(current_revision=lambda path:'old-revision', update_checkout=checkout),
    }
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('update_under_test', 'plugins/update.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module, app, checkout, steps, conversations


def msg(uid=11, command=None):
    status = NS(edit=AsyncMock())
    return NS(from_user=NS(id=uid), chat=NS(id=uid), command=command or ['update'], reply_text=AsyncMock(return_value=status)), status


class UpdateCommandTests(unittest.IsolatedAsyncioTestCase):
    def tearDown(self):
        maintenance.end_work(('copy',11))
        maintenance.end_update()

    async def test_only_owner_and_no_arbitrary_arguments(self):
        module, _, checkout, _, _ = load_update(UpdateResult('current','up to date'))
        other, _ = msg(uid=12)
        await module.update_command(None,other)
        other.reply_text.assert_not_awaited()
        checkout.assert_not_called()
        invalid, _ = msg(command=['update','--force'])
        await module.update_command(None,invalid)
        self.assertIn('without arguments',invalid.reply_text.await_args.args[0])
        checkout.assert_not_called()

    async def test_update_waits_for_active_copy_and_login(self):
        module, _, checkout, steps, _ = load_update(UpdateResult('current','up to date'))
        maintenance.begin_work(('copy',11))
        message, _ = msg()
        await module.update_command(None,message)
        self.assertIn('task or update',message.reply_text.await_args.args[0])
        checkout.assert_not_called()
        maintenance.end_work(('copy',11))
        steps[11] = 1
        message, _ = msg()
        await module.update_command(None,message)
        self.assertIn('login/settings',message.reply_text.await_args.args[0])
        checkout.assert_not_called()
        self.assertFalse(maintenance.is_updating())

    async def test_no_change_does_not_restart_and_unlocks(self):
        module, _, checkout, _, _ = load_update(UpdateResult('current','up to date'))
        message, status = msg()
        with patch.object(module, 'restart_bot', new=AsyncMock()) as restart:
            await module.update_command(None,message)
            status.edit.assert_awaited_once_with('up to date')
            restart.assert_not_awaited()
        checkout.assert_called_once()
        self.assertFalse(maintenance.is_updating())

    async def test_changed_update_schedules_restart(self):
        module, _, _, _, _ = load_update(UpdateResult('updated','Restarting'))
        message, status = msg()
        with patch.object(module, 'restart_bot', new=AsyncMock()) as restart:
            await module.update_command(None,message)
            await asyncio.sleep(0)
            status.edit.assert_awaited_once_with('Restarting')
            restart.assert_awaited_once_with(11)
        self.assertTrue(maintenance.is_updating())

    async def test_restart_failure_unlocks_and_notifies_owner(self):
        module, app, _, _, _ = load_update(UpdateResult('updated','Restarting'))
        maintenance.begin_update()
        module.userbot = NS(is_connected=True, storage=NS(save=AsyncMock()))
        extra_sender = NS(is_connected=True, storage=NS(save=AsyncMock()))
        extra_source = NS(is_connected=True, storage=NS(save=AsyncMock()))
        module.UB[11] = extra_sender
        module.UC[11] = extra_source
        with patch.object(module.os, 'execv', side_effect=OSError('failure')) as reexec, patch.object(module.asyncio, 'sleep', new=AsyncMock()):
            await module.restart_bot(11)
        reexec.assert_called_once_with(sys.executable, [sys.executable, *sys.argv])
        self.assertFalse(maintenance.is_updating())
        app.send_message.assert_awaited_once()
        self.assertEqual(app.send_message.await_args.args[0],11)
        app.storage.save.assert_awaited_once()
        module.userbot.storage.save.assert_awaited_once()
        extra_sender.storage.save.assert_awaited_once()
        extra_source.storage.save.assert_awaited_once()
        module.telethon_client.session.save.assert_called_once()

    async def test_session_save_failure_does_not_restart(self):
        module, app, _, _, _ = load_update(UpdateResult('updated','Restarting'))
        module.telethon_client.session.save.side_effect=OSError('disk failure')
        maintenance.begin_update()
        with patch.object(module.os,'execv') as reexec, patch.object(module.asyncio,'sleep',new=AsyncMock()):
            await module.restart_bot(11)
        reexec.assert_not_called()
        self.assertFalse(maintenance.is_updating())
        app.send_message.assert_awaited_once()

    async def test_unexpected_failure_does_not_leave_update_locked(self):
        module, _, checkout, _, _ = load_update(UpdateResult('error','failed'))
        checkout.side_effect=RuntimeError('secret diagnostic')
        message,status=msg()
        await module.update_command(None,message)
        self.assertIn('Update failed',status.edit.await_args.args[0])
        self.assertNotIn('secret diagnostic',status.edit.await_args.args[0])
        self.assertFalse(maintenance.is_updating())


class RestartProcessTests(unittest.TestCase):
    def test_real_exec_preserves_process_id_and_working_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'restart_check.py'
            script.write_text("""import asyncio, os, sys
if os.environ.get('CODERABBIT_TEST_REEXEC') == 'done':
    print('AFTER', os.getpid(), os.getcwd(), flush=True)
    raise SystemExit(0)
sys.path.insert(0, os.getcwd())
sys.path.insert(0, os.path.join(os.getcwd(), 'tests'))
from test_update_command import load_update
from utils.updater import UpdateResult
module, _, _, _, _ = load_update(UpdateResult('updated', 'restarting'))
os.environ['CODERABBIT_TEST_REEXEC'] = 'done'
print('BEFORE', os.getpid(), os.getcwd(), flush=True)
asyncio.run(module.restart_bot(11))
""")
            env = os.environ.copy()
            env.pop('CODERABBIT_TEST_REEXEC', None)
            result = subprocess.run([sys.executable, str(script)], cwd=os.getcwd(), env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = [line.split(' ', 2) for line in result.stdout.splitlines() if line.startswith(('BEFORE ', 'AFTER '))]
            self.assertEqual(len(lines), 2, result.stdout)
            self.assertEqual(lines[0][1:], lines[1][1:])


if __name__ == '__main__':
    unittest.main()
