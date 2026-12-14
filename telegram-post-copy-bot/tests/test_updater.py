import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from utils import updater


def git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.strip()


class GitUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.source = root / 'source'
        self.source.mkdir()
        git(self.source, 'init', '--initial-branch=main')
        git(self.source, 'config', 'user.name', 'Test User')
        git(self.source, 'config', 'user.email', 'test@example.invalid')
        self.source_bot = self.source / 'bot'
        self.source_bot.mkdir()
        (self.source_bot / 'main.py').write_text('initial\n')
        (self.source_bot / 'requirements.txt').write_text('example==1\n')
        git(self.source, 'add', '.')
        git(self.source, 'commit', '-m', 'initial')
        self.checkout = root / 'checkout'
        git(root, 'clone', str(self.source), str(self.checkout))
        git(self.checkout, 'config', 'user.name', 'Test User')
        git(self.checkout, 'config', 'user.email', 'test@example.invalid')
        self.bot = self.checkout / 'bot'
        self.running = git(self.checkout, 'rev-parse', 'HEAD')
        (self.bot / '.env').write_text('synthetic local config\n')
        (self.bot / 'session.data').write_text('local session\n')

    def tearDown(self):
        self.temp.cleanup()

    def remote_change(self, name='main.py', value='updated\n'):
        (self.source_bot / name).write_text(value)
        git(self.source, 'add', '.')
        git(self.source, 'commit', '-m', 'remote change')

    def test_fast_forward_preserves_local_untracked_files(self):
        self.remote_change()
        result = updater.update_checkout(self.bot, self.running)
        self.assertEqual(result.status, 'updated')
        self.assertEqual((self.bot / 'main.py').read_text(), 'updated\n')
        self.assertEqual((self.bot / '.env').read_text(), 'synthetic local config\n')
        self.assertEqual((self.bot / 'session.data').read_text(), 'local session\n')
        self.assertEqual(updater.update_checkout(self.bot, git(self.checkout, 'rev-parse', 'HEAD')).status, 'current')

    def test_tracked_changes_are_not_overwritten(self):
        (self.bot / 'main.py').write_text('local edits\n')
        self.remote_change()
        result = updater.update_checkout(self.bot, self.running)
        self.assertEqual(result.status, 'error')
        self.assertIn('local changes', result.message)
        self.assertEqual((self.bot / 'main.py').read_text(), 'local edits\n')

    def test_divergence_and_untracked_conflicts_are_not_overwritten(self):
        (self.bot / 'main.py').write_text('local commit\n')
        git(self.checkout, 'add', '.')
        git(self.checkout, 'commit', '-m', 'local commit')
        local_head = git(self.checkout, 'rev-parse', 'HEAD')
        self.remote_change(value='remote commit\n')
        result = updater.update_checkout(self.bot, self.running)
        self.assertEqual(result.status, 'error')
        self.assertEqual(git(self.checkout, 'rev-parse', 'HEAD'), local_head)
        self.assertEqual((self.bot / 'main.py').read_text(), 'local commit\n')

    def test_untracked_conflict_is_preserved(self):
        (self.bot / 'new.py').write_text('local untracked\n')
        self.remote_change(name='new.py', value='remote file\n')
        result = updater.update_checkout(self.bot, self.running)
        self.assertEqual(result.status, 'error')
        self.assertEqual((self.bot / 'new.py').read_text(), 'local untracked\n')
        self.assertEqual(git(self.checkout, 'rev-parse', 'HEAD'), self.running)

    def test_dependency_failure_can_be_retried_without_losing_running_revision(self):
        self.remote_change(name='requirements.txt', value='example==2\n')
        original = updater._command
        attempts = []
        def fake_command(args, cwd, timeout=120):
            if args[0] == sys.executable:
                attempts.append(args)
                return subprocess.CompletedProcess(args, 1 if len(attempts) == 1 else 0, '', 'private log')
            return original(args, cwd, timeout)
        with patch.object(updater, '_command', side_effect=fake_command):
            first = updater.update_checkout(self.bot, self.running)
            self.assertEqual(first.status, 'error')
            self.assertNotIn('private log', first.message)
            second = updater.update_checkout(self.bot, self.running)
        self.assertEqual(second.status, 'updated')
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0][1:4], ['-m', 'pip', 'install'])

    def test_git_and_pip_are_noninteractive(self):
        completed = subprocess.CompletedProcess(['git'], 0, '', '')
        with patch.object(updater.subprocess, 'run', return_value=completed) as run:
            updater._command(['git', 'status'], self.bot)
        self.assertEqual(run.call_args.kwargs['stdin'], subprocess.DEVNULL)
        self.assertEqual(run.call_args.kwargs['env']['GIT_TERMINAL_PROMPT'], '0')
        self.assertEqual(run.call_args.kwargs['env']['PIP_NO_INPUT'], '1')

    def test_missing_upstream_fails_safely(self):
        git(self.checkout, 'checkout', '--detach')
        result = updater.update_checkout(self.bot, self.running)
        self.assertEqual(result.status, 'error')
        self.assertIn('tracked branch', result.message)


if __name__ == '__main__':
    unittest.main()
