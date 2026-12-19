import asyncio
import base64
import fcntl
import io
import logging
import os
import re
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import qrcode
from pyrogram import Client, enums, errors, filters, idle, types

from mapping import Invalid, require
from media_transfer import clear_interrupted_downloads
from queue_store import ACTIVE, Store
from user_session import UserSession
from worker import Worker, summary


def login_qr_image(token):
    encoded = base64.urlsafe_b64encode(token).rstrip(b"=").decode("ascii")
    image = qrcode.make(f"tg://login?token={encoded}")
    output = io.BytesIO()
    output.name = "telegram-login.png"
    image.save(output, format="PNG")
    output.seek(0)
    return output


def settings():
    require(
        all(
            os.environ.get(k, "").strip()
            for k in ("API_ID", "API_HASH", "BOT_TOKEN", "OWNER_ID")
        ),
        "missing credentials",
    )
    bindings = {}
    for row in filter(None, os.environ.get("CORNING_BINDINGS", "").split(",")):
        name, uid, db = row.strip().lower().lstrip("@").split(":")
        require(
            re.fullmatch(r"[a-z0-9_]{2,29}bot", name) and name not in bindings,
            "invalid bot",
        )
        bindings[name] = [int(uid), int(db)]
    sources = set(
        map(int, filter(None, os.environ.get("SOURCE_CHANNELS", "").split(",")))
    )
    dest = (
        int(os.environ["DESTINATION_CHANNEL"])
        if os.environ.get("DESTINATION_CHANNEL")
        else None
    )
    cfg = SimpleNamespace(
        bindings=bindings,
        sources=sources,
        dest=dest,
        position=os.getenv("LINK_POSITION", "after"),
        owner=int(os.environ["OWNER_ID"]),
    )
    validate_routes(cfg)
    return cfg


def validate_routes(cfg):
    sources, dest, bindings, position = (
        cfg.sources,
        cfg.dest,
        cfg.bindings,
        cfg.position,
    )
    channels = [
        *sources,
        *([dest] if dest is not None else []),
        *(db for uid, db in bindings.values()),
    ]
    require(
        len(set(channels)) == len(channels) and all(x < -(10**12) for x in channels),
        "channels must be distinct",
    )
    require(
        len({uid for uid, db in bindings.values()}) == len(bindings), "duplicate bot id"
    )
    require(position in ("before", "after"), "invalid link position")


def load_routes(store, cfg):
    routes = store.get("routes")
    if routes is not None:
        cfg.sources = set(routes["sources"])
        cfg.dest = routes["dest"]
        cfg.bindings = routes["bindings"]
        cfg.position = routes["position"]
        validate_routes(cfg)


def set_routes(store, cfg, **changes):
    routes = {
        "sources": sorted(cfg.sources),
        "dest": cfg.dest,
        "bindings": dict(cfg.bindings),
        "position": cfg.position,
    }
    routes.update(changes)
    candidate = SimpleNamespace(**routes)
    validate_routes(candidate)
    store.set("routes", routes)
    load_routes(store, cfg)


def command(store, cfg, text, resolved_bot=None):
    args = text.split()
    require(args, "send private post links")
    cmd = args.pop(0).lower()
    if cmd == "/start":
        return "/login • /login qr • /settings • /source • /destination • /position • /filebot • /queue • /preview"
    if cmd == "/settings":
        return (
            f"Sources: {', '.join(map(str, sorted(cfg.sources))) or 'not set'}\n"
            f"Destination: {cfg.dest or 'not set'}\nPosition: {cfg.position}\n"
            + command(store, cfg, "/filebot list")
            + "\n/source add|remove -100CHANNEL_ID\n/destination set -100CHANNEL_ID"
            "\n/filebot add @BotUsername -100DATABASE_ID\n/position before|after"
        )
    if cmd == "/source":
        require(
            len(args) == 2 and args[0] in ("add", "remove"),
            "Use /source add|remove -100CHANNEL_ID",
        )
        try:
            channel = int(args[1])
        except ValueError:
            raise Invalid("invalid channel ID")
        sources = set(cfg.sources)
        if args[0] == "add":
            sources.add(channel)
        else:
            require(channel in sources, "unknown source")
            sources.remove(channel)
        set_routes(store, cfg, sources=sorted(sources))
        return command(store, cfg, "/settings")
    if cmd == "/destination":
        require(
            len(args) == 2 and args[0] == "set", "Use /destination set -100CHANNEL_ID"
        )
        try:
            channel = int(args[1])
        except ValueError:
            raise Invalid("invalid channel ID")
        set_routes(store, cfg, dest=channel)
        return command(store, cfg, "/settings")
    if cmd == "/position":
        require(
            len(args) == 1 and args[0] in ("before", "after"),
            "Use /position before|after",
        )
        set_routes(store, cfg, position=args[0])
        return command(store, cfg, "/settings")
    if cmd == "/update":
        current = store.get("update", {})
        if args == ["status"]:
            if current.get("state") in ("requested", "running", "replacing"):
                return "Update: " + current["state"]
            return "Update: " + (
                current.get("message") or current.get("state") or "idle"
            )
        if args == ["cancel"]:
            store.cancel_requested_update()
            return "Waiting update cancelled"
        require(not args, "Use /update, /update status or /update cancel")
        require(
            current.get("state") not in ("requested", "running", "replacing"),
            "Update already running",
        )
        store.set(
            "update",
            {
                "state": "requested",
                "id": uuid.uuid4().hex,
                "previous_paused": bool(store.get("paused")),
            },
        )
        return "Update requested. Queue waits until the update finishes."
    if cmd == "/filebot":
        bots = store.get("bots", {})
        selected = store.get("selected")
        if args == ["list"]:
            return (
                "\n".join(
                    f"{'*' if selected == b else ''}@{b} {db}"
                    for b, (_, db) in bots.items()
                )
                or "No bots"
            )
        if args == ["off"]:
            store.set("selected", None)
            return "New submissions disabled"
        require(
            len(args) >= 2 and args[1].startswith("@"), "expected action @BotUsername"
        )
        name = args[1][1:].lower()
        if args[0] == "add" and len(args) == 3:
            binding = cfg.bindings.get(name)
            if resolved_bot is not None:
                require(
                    re.fullmatch(r"[a-z0-9_]{2,29}bot", name), "invalid bot username"
                )
                try:
                    proposed = [int(resolved_bot), int(args[2])]
                except ValueError:
                    raise Invalid("invalid channel ID")
                require(
                    not binding or binding == proposed,
                    "existing bot/database binding cannot be changed",
                )
                new_bindings = dict(cfg.bindings)
                new_bindings[name] = proposed
                set_routes(store, cfg, bindings=new_bindings)
                binding = proposed
            require(
                binding and str(binding[1]) == args[2], "check bot/database pairing"
            )
            bots[name] = binding
            store.set("bots", bots)
        elif name in bots and args[0] == "use":
            store.set("selected", name)
        elif name in bots and args[0] == "remove":
            del bots[name]
            store.set("bots", bots)
            if name == selected:
                store.set("selected", None)
        else:
            raise Invalid("unknown command or bot")
        return command(store, cfg, "/filebot list")
    if cmd not in ("/queue", "/preview", "/confirm"):
        return store.enqueue([cmd, *args], cfg)
    jobs = store.find(*ACTIVE)
    if cmd in ("/preview", "/confirm"):
        require(jobs and jobs[0]["status"] == "Link generated", "no pending preview")
        j = jobs[0]
        if cmd == "/confirm":
            require(args == [str(j["id"])], "wrong preview ID")
            j["approved"] = True
        store.save(j, "Queued")
        return summary(j)
    if not args or args == ["done"]:
        states = (
            ("Published", "Cancelled", "Failed", "Uncertain")
            if args
            else (*ACTIVE, "Failed", "Uncertain")
        )
        rows = store.find(*states)
        return (
            ("Paused" if store.get("paused") else "Running")
            + f" ({len(rows)})\n"
            + "\n".join(summary(j) for j in (rows[-50:] if args else rows[:50]))
        )
    if args in (["pause"], ["resume"]):
        store.set("paused", args == ["pause"])
        return "Paused after current operation" if store.get("paused") else "Running"
    if args in (["cancel"], ["discard"]):
        waiting = [j for j in jobs if j["status"] in ("Queued", "Link generated")]
        require(waiting, "no waiting job")
        targets = waiting[:1] if args == ["cancel"] else waiting
        for j in targets:
            store.save(j, "Cancelled")
        return f"Cancelled {len(targets)} waiting job(s)"
    if args[0] == "resolve" and len(args) >= 2 and args[1].isdigit():
        j = store.job(int(args[1]))
        require(j["status"] in ("Failed", "Uncertain"), "job not recoverable")
        if j["status"] == "Uncertain":
            if args[2:] == ["cancel"]:
                store.save(j, "Cancelled", "owner closed after inspection")
                return summary(j)
            if args[2:] != ["retry"]:
                return (
                    summary(j)
                    + "\nInspect DB and destination. If the DB upload is present, use "
                    f"/queue resolve {j['id']} upload DB_MESSAGE_ID [DB_MESSAGE_ID ...]."
                    "\nAppend retry only if not sent, or cancel to close."
                )
        j["approved"] = False
        store.save(j, "Queued")
        return summary(j)
    raise Invalid("unknown queue command")


async def main():
    cfg = settings()
    path = Path(os.getenv("DATA_DIR", "data"))
    path.mkdir(exist_ok=True)
    lock = (path / "worker.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    store = Store(path / "queue.sqlite")
    load_routes(store, cfg)
    client = Client(
        "automation",
        api_id=int(os.environ["API_ID"]),
        api_hash=os.environ["API_HASH"],
        bot_token=os.environ["BOT_TOKEN"],
        in_memory=True,
        workers=1,
        parse_mode=enums.ParseMode.DISABLED,
        sleep_threshold=0,
    )
    session_directory = path / "user-session"
    session_directory.mkdir(mode=0o700, exist_ok=True)
    session_directory.chmod(0o700)
    clear_interrupted_downloads(session_directory)
    user_session = UserSession(
        session_directory, int(os.environ["API_ID"]), os.environ["API_HASH"]
    )
    worker = Worker(client, store, cfg, user_session)
    operation_lock = asyncio.Lock()
    qr_task = None

    async def notify(text):
        for offset in range(0, len(text), 3500):
            try:
                await client.send_message(
                    cfg.owner,
                    text[offset : offset + 3500],
                    disable_web_page_preview=True,
                    reply_markup=types.ReplyKeyboardMarkup(
                        [["/settings", "/queue"], ["/update"]], resize_keyboard=True
                    ),
                )
            except errors.FloodWait as e:
                await asyncio.sleep(e.value)
                await client.send_message(
                    cfg.owner,
                    text[offset : offset + 3500],
                    disable_web_page_preview=True,
                )

    async def qr_login():
        qr_message = None
        try:
            while True:
                async with operation_lock:
                    if user_session.stage != "qr":
                        return
                    result = await user_session.qr_exchange()
                    if qr_message:
                        await qr_message.delete()
                        qr_message = None
                    if isinstance(result, str):
                        await notify(result)
                        return
                    qr_message = await client.send_photo(
                        cfg.owner,
                        login_qr_image(result.token),
                        caption=(
                            "On a device already signed in to your account, open Telegram "
                            "Settings > Devices > Link Desktop Device and scan this QR. "
                            "Only scan it yourself; it grants account access. "
                            "This code refreshes automatically. /login cancel stops login."
                        ),
                    )
                    expires = result.expires
                await user_session.wait_for_qr_update(expires)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - do not leak login tokens
            async with operation_lock:
                await user_session.close()
            try:
                detail = str(exc) if isinstance(exc, Invalid) else type(exc).__name__
                await notify("QR login failed: " + detail)
            except Exception:
                pass
        finally:
            if qr_message:
                try:
                    await qr_message.delete()
                except Exception:
                    pass

    @client.on_message(
        filters.private & filters.user(cfg.owner) & filters.text & filters.incoming
    )
    async def handle(_, m):
        nonlocal qr_task
        try:
            async with operation_lock:
                resolved_bot = None
                parts = m.text.split()
                if parts == ["/login", "cancel"]:
                    if user_session.stage:
                        if qr_task and not qr_task.done():
                            qr_task.cancel()
                        await user_session.close()
                        response = "Login cancelled."
                    else:
                        response = "No login in progress."
                elif user_session.stage == "qr":
                    response = "Scan the QR code or send /login cancel."
                elif user_session.stage:
                    try:
                        deleted = await m.delete()
                        require(deleted, "Login message was not deleted")
                    except Exception:  # noqa: BLE001 - fail closed if a credential cannot be deleted
                        await user_session.close()
                        raise Invalid(
                            "Could not delete the login message; login cancelled. Delete it manually."
                        )
                    response = await user_session.reply(m.text)
                elif parts == ["/login"]:
                    response = await user_session.begin()
                elif parts == ["/login", "qr"]:
                    response = await user_session.begin_qr()
                    if user_session.stage == "qr":
                        qr_task = asyncio.create_task(qr_login())
                elif parts == ["/logout"]:
                    response = await user_session.logout()
                else:
                    response = None
                if response is not None:
                    await notify(response)
                    return
                if len(parts) == 4 and parts[:2] == ["/filebot", "add"]:
                    bot = await client.get_users(parts[2])
                    require(
                        bot.is_bot
                        and (bot.username or "").lower()
                        == parts[2].lstrip("@").lower(),
                        "bot identity mismatch",
                    )
                    try:
                        channel = int(parts[3])
                    except ValueError:
                        raise Invalid("invalid channel ID")
                    await worker.admin(channel, "me")
                    await worker.admin(channel, bot.id)
                    resolved_bot = bot.id
                if (len(parts) == 3 and parts[:2] == ["/source", "add"]) or (
                    len(parts) == 3 and parts[:2] == ["/destination", "set"]
                ):
                    try:
                        channel = int(parts[2])
                    except ValueError:
                        raise Invalid("invalid channel ID")
                    if parts[0] == "/source":
                        await worker.check_source(channel)
                    else:
                        chat = await client.get_chat(channel)
                        require(
                            chat.type == enums.ChatType.CHANNEL and chat.id == channel,
                            "expected channel",
                        )
                        await worker.admin(channel, "me")
                if len(parts) >= 4 and parts[:2] == ["/queue", "resolve"] and parts[3] == "upload":
                    require(
                        5 <= len(parts) <= 14
                        and all(re.fullmatch(r"[1-9][0-9]{0,9}", p) for p in [parts[2], *parts[4:]]),
                        "Use /queue resolve JOB_ID upload DB_MESSAGE_ID [DB_MESSAGE_ID ...]",
                    )
                    ids = [int(p) for p in parts[4:]]
                    require(all(i < 2**31 for i in ids), "Invalid DB message ID")
                    response = await worker.recover_upload(store.job(int(parts[2])), ids)
                else:
                    response = command(store, cfg, m.text, resolved_bot)
        except Invalid as e:
            response = str(e)
        except Exception as e:  # noqa: BLE001 - report type only; never disclose credentials
            response = type(e).__name__
        try:
            await notify(response)
        except Exception as exc:  # noqa: BLE001 - avoid leaking exception details or tokens
            print("Reply failed:", type(exc).__name__, flush=True)

    async def loop():
        while True:
            async with operation_lock:
                update = store.get("update", {})
                if update.get("state") in ("requested", "running", "replacing"):
                    result = None
                elif update.get("state") in ("done", "failed"):
                    result = update.get("message", "Update finished")
                else:
                    result = await worker.tick()
            if result:
                try:
                    await notify(result)
                    if update.get("state") in ("done", "failed"):
                        async with operation_lock:
                            if store.get("update", {}).get("id") == update.get("id"):
                                store.set("update", {})
                except Exception as exc:  # noqa: BLE001 - keep queue alive after notification errors
                    print("Notification failed:", type(exc).__name__, flush=True)
            await asyncio.sleep(1)

    async def health():
        while client.is_connected:
            (path / "heartbeat").write_text(str(time.time()))
            await asyncio.sleep(20)

    print("Connecting to Telegram...", flush=True)
    try:
        async with client:
            print(
                "Telegram connected:",
                f"@{client.me.username}" if client.me.username else "bot account",
                flush=True,
            )
            async with operation_lock:
                try:
                    await asyncio.wait_for(user_session.restore(), timeout=15)
                except TimeoutError:
                    await user_session.close()
                    print("User session restore timed out; use /login", flush=True)
            tasks = [asyncio.create_task(fn()) for fn in (loop, health, idle)]
            done, pending = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                task.result()
    finally:
        try:
            if qr_task:
                qr_task.cancel()
                await asyncio.gather(qr_task, return_exceptions=True)
            await user_session.close()
        finally:
            store.sql.close()
            lock.close()


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(main())
    except Exception as e:  # noqa: BLE001 - avoid printing connection secrets
        print(
            "Startup/worker failed:",
            str(e) if isinstance(e, Invalid) else type(e).__name__,
        )
        raise SystemExit(1)
