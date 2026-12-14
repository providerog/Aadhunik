"""Fast-forward this checkout and install newly required dependencies."""

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class UpdateResult:
    status: str  # "updated", "current", or "error"
    message: str


def _command(args, cwd, timeout=120):
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    env['PIP_DISABLE_PIP_VERSION_CHECK'] = '1'
    env['PIP_NO_INPUT'] = '1'
    return subprocess.run(args, cwd=cwd, env=env, text=True, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)


def current_revision(bot_dir):
    try:
        result = _command(['git', 'rev-parse', '--verify', 'HEAD'], bot_dir, timeout=10)
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return None


def update_checkout(bot_dir, running_revision):
    """Return a safe status without exposing Git output or credentials."""
    try:
        root = _command(['git', 'rev-parse', '--show-toplevel'], bot_dir)
        branch = _command(['git', 'symbolic-ref', '--quiet', '--short', 'HEAD'], bot_dir)
        upstream = _command(['git', 'rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{upstream}'], bot_dir)
        if root.returncode or branch.returncode or upstream.returncode or not running_revision:
            return UpdateResult('error', 'Git checkout or tracked branch not found. Check the bot installation.')
        status = _command(['git', 'status', '--porcelain', '--untracked-files=no'], bot_dir)
        if status.returncode:
            return UpdateResult('error', 'Could not check local Git changes.')
        if status.stdout.strip():
            return UpdateResult('error', 'Tracked files have local changes. Resolve them before updating.')
        pull = _command(['git', 'pull', '--ff-only', '--no-rebase'], bot_dir)
        if pull.returncode:
            return UpdateResult('error', 'Git pull failed. Check repository access, branch history and conflicting files.')
        new_revision = current_revision(bot_dir)
        if not new_revision:
            return UpdateResult('error', 'Could not determine the updated Git revision.')
        if new_revision == running_revision:
            return UpdateResult('current', 'Bot is already up to date.')
        root_path = Path(root.stdout.strip()).resolve()
        requirements = Path(bot_dir).resolve() / 'requirements.txt'
        relative = os.path.relpath(requirements, root_path)
        diff = _command(['git', 'diff', '--quiet', running_revision, new_revision, '--', relative], root_path)
        if diff.returncode not in (0, 1):
            return UpdateResult('error', 'Could not check dependency changes; retry /update.')
        if diff.returncode == 1:
            installed = _command([sys.executable, '-m', 'pip', 'install', '-r', str(requirements)], bot_dir, timeout=300)
            if installed.returncode:
                return UpdateResult('error', 'Dependency installation failed; the old bot remains active. Check package access and retry /update.')
        return UpdateResult('updated', 'Update installed. Restarting the bot...')
    except subprocess.TimeoutExpired:
        return UpdateResult('error', 'Update timed out. Check network access and retry.')
    except (OSError, UnicodeError):
        return UpdateResult('error', 'Could not run Git or install dependencies on the server.')
