"""Update the controller image on an owner request stored in the shared database."""

import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

BRANCH = "coderabbit/telegram-media-automation-bot/5969fb87"
REPOSITORY = "https://github.com/providerog/Aadhunik.git"
CHECKOUT = Path("/checkout")
DB = Path("/app/data/queue.sqlite")


class UpdateError(Exception):
    pass


def run(args, *, capture=False, timeout=900, cwd=None):
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    if env.get("GITHUB_TOKEN"):
        env["GIT_ASKPASS"] = "/usr/local/bin/git_askpass.py"
    try:
        result = subprocess.run(
            args,
            cwd=cwd or CHECKOUT / "corning-media",
            env=env,
            timeout=timeout,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            text=True,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError("Command failed or timed out") from exc
    if result.returncode:
        raise UpdateError("Command failed: " + " ".join(args[:2]))
    return result.stdout.strip() if capture else ""


def git(*args, capture=False):
    return run(["git", "-c", "safe.directory=/checkout", *args], capture=capture)


def apply_update():
    if git("remote", "get-url", "origin", capture=True).removesuffix(
        ".git"
    ) != REPOSITORY.removesuffix(".git"):
        raise UpdateError("Unexpected origin; update stopped")
    if git("branch", "--show-current", capture=True) != BRANCH:
        raise UpdateError("Wrong checkout branch; update stopped")
    if git("status", "--porcelain", "--untracked-files=no", capture=True):
        raise UpdateError("Checkout has tracked local changes; update stopped")
    git("fetch", "--no-tags", "origin", "refs/heads/" + BRANCH)
    git("merge", "--ff-only", "FETCH_HEAD")
    commit = git("rev-parse", "HEAD", capture=True)
    run(["docker", "compose", "build", "updater"])
    # The original Compose project name and its existing persistent volume are retained.
    run(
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
        ]
    )
    return "Update applied: " + commit[:12]


def read_update(db):
    row = db.execute("SELECT value FROM settings WHERE key='update'").fetchone()
    return json.loads(row[0]) if row else {}


def write_update(db, update):
    db.execute(
        "INSERT OR REPLACE INTO settings VALUES('update', ?)", (json.dumps(update),)
    )


def helper_name(update_id):
    if (
        not update_id
        or any(c not in "0123456789abcdef" for c in update_id)
        or len(update_id) > 32
    ):
        raise UpdateError("Invalid update request")
    return "corning-update-" + update_id


def helper_running(update_id):
    try:
        return (
            run(
                [
                    "docker",
                    "inspect",
                    "--format",
                    "{{.State.Running}}",
                    helper_name(update_id),
                ],
                capture=True,
            )
            == "true"
        )
    except UpdateError:
        return False


def recover(db):
    with db:
        update = read_update(db)
        interrupted = update.get("state") == "running"
        if update.get("state") == "replacing":
            interrupted = not helper_running(update.get("id"))
        if interrupted:
            update.update(
                state="failed",
                message="Updater interrupted; check deployment before retrying.",
            )
            write_update(db, update)


def replace_self(update_id):
    if not os.environ.get("COMPOSE_PROJECT_NAME"):
        raise UpdateError("Updater container identity is unavailable")
    containers = run(
        ["docker", "compose", "ps", "--all", "-q", "updater"], capture=True
    ).splitlines()
    if len(containers) != 1:
        raise UpdateError("Expected one updater container")
    container_id = containers[0]
    image = run(
        ["docker", "inspect", "--format", "{{.Image}}", container_id], capture=True
    )
    template = (
        '{{range .Mounts}}{{if eq .Destination "/checkout"}}{{.Source}}{{end}}{{end}}'
    )
    checkout_path = run(
        ["docker", "inspect", "--format", template, container_id], capture=True
    )
    if not Path(checkout_path).is_absolute() or ":" in checkout_path:
        raise UpdateError("Updater checkout mount is unavailable")
    args = [
        "docker",
        "run",
        "--rm",
        "-d",
        "--name",
        helper_name(update_id),
        "--volumes-from",
        container_id,
    ]
    if checkout_path != "/checkout":
        args += ["-v", f"{checkout_path}:{checkout_path}"]
    args += [
        "-w",
        str(Path(checkout_path) / "corning-media"),
        "-e",
        "COMPOSE_PROJECT_NAME",
        "-e",
        "GITHUB_TOKEN",
        "--entrypoint",
        "python3",
        image,
        "/usr/local/bin/updater.py",
        "--finish",
        update_id,
        checkout_path,
    ]
    run(args)


def finish(db, update_id, state, message):
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = read_update(db)
        if current.get("id") == update_id and current.get("state") in (
            "running",
            "replacing",
        ):
            current.update(state=state, message=message)
            write_update(db, current)


def finish_replacement(update_id, checkout_path):
    try:
        run(
            [
                "docker",
                "compose",
                "up",
                "-d",
                "--no-deps",
                "--wait",
                "--wait-timeout",
                "180",
                "updater",
            ],
            cwd=Path(checkout_path) / "corning-media",
        )
        state, message = "done", "Update applied; bot and updater are healthy."
    except Exception:  # noqa: BLE001 - report without exposing credentials
        state, message = (
            "failed",
            "Updater replacement failed; check deployment before retrying.",
        )
    with sqlite3.connect(DB, timeout=30) as db:
        finish(db, update_id, state, message)


def process_one(db):
    with db:
        db.execute("BEGIN IMMEDIATE")
        update = read_update(db)
        if update.get("state") != "requested":
            return False
        update["state"] = "running"
        write_update(db, update)
    try:
        message = apply_update()
        with db:
            current = read_update(db)
            if current.get("id") != update["id"] or current.get("state") != "running":
                raise UpdateError("Update request changed")
            current.update(state="replacing", message=message)
            write_update(db, current)
        replace_self(update["id"])
    except Exception as exc:  # noqa: BLE001 - persist an update failure without exposing secrets
        message = (
            str(exc)
            if isinstance(exc, UpdateError)
            else "Update failed; inspect updater service."
        )
        finish(db, update["id"], "failed", message)
    return True


def main():
    Path("/app/data").mkdir(exist_ok=True)
    with open("/app/data/updater.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while not DB.exists():
            time.sleep(2)
        with sqlite3.connect(DB, timeout=30) as db:
            # The controller creates the schema before it can accept an update.
            recover(db)
            while True:
                if read_update(db).get("state") == "replacing":
                    recover(db)
                process_one(db)
                Path("/tmp/updater_heartbeat").touch()
                time.sleep(2)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--finish":
        finish_replacement(sys.argv[2], sys.argv[3])
    else:
        main()
