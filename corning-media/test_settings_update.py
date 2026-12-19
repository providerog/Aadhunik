import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import updater
from app import command, load_routes, settings
from mapping import Invalid
from queue_store import Store

SRC, DEST, DB, DB2 = -1001234567890, -1001234567891, -1001234567892, -1001234567893


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = str(Path(self.tmp.name) / "queue.sqlite")
        self.s = Store(self.db_path)
        self.addCleanup(self.s.sql.close)
        self.env = {
            "API_ID": "1",
            "API_HASH": "fake",
            "BOT_TOKEN": "fake",
            "OWNER_ID": "1",
        }
        with patch.dict("os.environ", self.env, clear=True):
            self.cfg = settings()

    def cmd(self, text, resolved_bot=None):
        return command(self.s, self.cfg, text, resolved_bot)

    def test_bootstrap_and_persist(self):
        with self.assertRaises(Invalid):
            self.cmd("https://t.me/c/1234567890/1")
        self.cmd(f"/source add {SRC}")
        self.cmd(f"/destination set {DEST}")
        self.cmd("/position before")
        self.cmd(f"/filebot add @ExampleBot {DB}", 111)
        self.cmd("/filebot use @ExampleBot")
        self.cmd("https://t.me/c/1234567890/1")
        with patch.dict("os.environ", self.env, clear=True):
            restarted = settings()
        load_routes(self.s, restarted)
        self.assertEqual(restarted.sources, {SRC})
        self.assertEqual(restarted.dest, DEST)
        self.assertEqual(restarted.bindings, {"examplebot": [111, DB]})
        self.assertEqual(restarted.position, "before")
        job = self.s.job(1)
        self.assertEqual((job["uid"], job["db"], job["dest"]), (111, DB, DEST))

    def test_conflicts_preserve_current_pairing(self):
        self.cmd(f"/source add {SRC}")
        self.cmd(f"/destination set {DEST}")
        self.cmd(f"/filebot add @ExampleBot {DB}", 111)
        with self.assertRaises(Invalid):
            self.cmd(f"/filebot add @ExampleBot {DB2}", 111)
        with self.assertRaises(Invalid):
            self.cmd(f"/filebot add @OtherBot {DB}", 222)
        with self.assertRaises(Invalid):
            self.cmd(f"/destination set {SRC}")
        self.assertEqual(self.cfg.bindings, {"examplebot": [111, DB]})
        self.assertEqual(self.cfg.dest, DEST)

    def test_update_request_and_pause(self):
        self.s.set("paused", True)
        self.cmd("/update")
        request = self.s.get("update")
        self.assertEqual(request["state"], "requested")
        self.assertTrue(request["previous_paused"])
        with self.assertRaises(Invalid):
            self.cmd("/update")
        self.assertIn("requested", self.cmd("/update status"))
        self.assertIn("cancelled", self.cmd("/update cancel"))
        self.assertEqual(self.s.get("update"), {})
        self.s.set("update", {"state": "running", "id": "running"})
        with self.assertRaises(Invalid):
            self.cmd("/update cancel")
        self.s.set(
            "update",
            {"state": "replacing", "id": "abcdef", "message": "Update applied: abc"},
        )
        self.assertEqual(self.cmd("/update status"), "Update: replacing")

    def test_updater_result_and_interrupted_recovery(self):
        self.cmd("/update")
        with sqlite3.connect(self.db_path) as db:
            with (
                patch.object(
                    updater, "apply_update", return_value="Update applied: abc"
                ),
                patch.object(updater, "replace_self") as replacement,
            ):
                self.assertTrue(updater.process_one(db))
            request = updater.read_update(db)
            self.assertEqual(request["state"], "replacing")
            replacement.assert_called_once_with(request["id"])
            with patch.object(updater, "helper_running", return_value=True):
                updater.recover(db)
            self.assertEqual(updater.read_update(db)["state"], "replacing")
            updater.finish(db, request["id"], "done", "Updated")
            self.assertEqual(updater.read_update(db)["state"], "done")
            request = updater.read_update(db)
            request["state"] = "running"
            updater.write_update(db, request)
            db.commit()
            updater.recover(db)
            self.assertEqual(updater.read_update(db)["state"], "failed")

    def test_missing_replacement_helper_recovers(self):
        self.s.set("update", {"state": "replacing", "id": "abcdef"})
        with sqlite3.connect(self.db_path) as db:
            with patch.object(updater, "helper_running", return_value=False):
                updater.recover(db)
            self.assertEqual(updater.read_update(db)["state"], "failed")

    def test_replacement_helper_uses_compose_container_and_host_checkout(self):
        with (
            patch.dict(os.environ, {"COMPOSE_PROJECT_NAME": "test"}),
            patch.object(
                updater,
                "run",
                side_effect=["container-id", "sha256:image", "/srv/project", ""],
            ) as run,
        ):
            updater.replace_self("abcdef")
        arguments = run.call_args_list[-1].args[0]
        self.assertIn("container-id", arguments)
        self.assertIn("/srv/project:/srv/project", arguments)
        self.assertIn("/srv/project/corning-media", arguments)

    def test_update_git_safety_and_fixed_compose_target(self):
        commands = []

        def fake_run(args, **kwargs):
            commands.append(args)
            if "get-url" in args:
                return updater.REPOSITORY
            if "--show-current" in args:
                return updater.BRANCH
            if "--porcelain" in args:
                return ""
            if "rev-parse" in args:
                return "a" * 40
            return ""

        with patch.object(updater, "run", side_effect=fake_run):
            self.assertIn("a" * 12, updater.apply_update())
        self.assertIn(
            [
                "docker",
                "compose",
                "up",
                "-d",
                "--build",
                "--no-deps",
                "--wait",
                "--wait-timeout",
                "180",
                "automation",
            ],
            commands,
        )
        with (
            patch.object(updater, "run", return_value="https://wrong.example/repo"),
            self.assertRaises(updater.UpdateError),
        ):
            updater.apply_update()

    def test_update_failure_records_no_exception_details(self):
        self.cmd("/update")
        with sqlite3.connect(self.db_path) as db:
            with patch.object(
                updater, "apply_update", side_effect=RuntimeError("secret")
            ):
                updater.process_one(db)
            update = updater.read_update(db)
            self.assertEqual(update["state"], "failed")
            self.assertNotIn("secret", json.dumps(update))

    def test_update_fetches_fast_forward_in_isolated_repository(self):
        root = Path(self.tmp.name)
        origin = root / "origin.git"
        writer = root / "writer"
        checkout = root / "checkout"
        bin_dir = root / "bin"
        log = root / "docker.log"

        def git(*args, cwd=None):
            return subprocess.run(
                ["git", *args],
                cwd=cwd,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

        git("init", "--bare", str(origin))
        git("init", "-b", updater.BRANCH, str(writer))
        git("config", "user.name", "Test", cwd=writer)
        git("config", "user.email", "test@example.invalid", cwd=writer)
        (writer / "corning-media").mkdir()
        target = writer / "corning-media" / "fixture.txt"
        target.write_text("old")
        git("add", ".", cwd=writer)
        git("commit", "-m", "old", cwd=writer)
        git("remote", "add", "origin", str(origin), cwd=writer)
        git("push", "origin", updater.BRANCH, cwd=writer)
        git("clone", "--branch", updater.BRANCH, str(origin), str(checkout))
        target.write_text("new")
        git("commit", "-am", "new", cwd=writer)
        expected = git("rev-parse", "HEAD", cwd=writer)
        git("push", "origin", updater.BRANCH, cwd=writer)
        bin_dir.mkdir()
        docker = bin_dir / "docker"
        docker.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$DOCKER_TEST_LOG"\n')
        docker.chmod(0o755)
        with (
            patch.object(updater, "CHECKOUT", checkout),
            patch.object(updater, "REPOSITORY", str(origin)),
            patch.dict(
                os.environ,
                {
                    "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "DOCKER_TEST_LOG": str(log),
                },
            ),
        ):
            result = updater.apply_update()
            self.assertIn(expected[:12], result)
            self.assertEqual(
                (checkout / "corning-media" / "fixture.txt").read_text(), "new"
            )
            self.assertIn("--wait", log.read_text())
            (checkout / "corning-media" / "fixture.txt").write_text("local change")
            with self.assertRaises(updater.UpdateError):
                updater.apply_update()
