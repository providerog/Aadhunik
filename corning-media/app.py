import asyncio
import fcntl
import logging
import os
import re
import time
from pathlib import Path
from types import SimpleNamespace

from pyrogram import Client, enums, filters, idle, errors
from mapping import Invalid, require
from queue_store import Store, ACTIVE
from worker import Worker, summary


def settings():
    require(
        all(
            os.environ.get(k, "").strip()
            for k in ("API_ID", "API_HASH", "BOT_TOKEN", "OWNER_ID")
        ),
        "missing credentials",
    )
    bindings = {}
    for row in os.environ["CORNING_BINDINGS"].split(","):
        name, uid, db = row.strip().lower().lstrip("@").split(":")
        require(
            re.fullmatch(r"[a-z0-9_]{2,29}bot", name) and name not in bindings,
            "invalid bot",
        )
        bindings[name] = [int(uid), int(db)]
    sources = set(map(int, os.environ["SOURCE_CHANNELS"].split(",")))
    dest = int(os.environ["DESTINATION_CHANNEL"])
    channels = [*sources, dest, *(db for uid, db in bindings.values())]
    position = os.getenv("LINK_POSITION", "after")
    require(
        len(set(channels)) == len(channels) and all(x < -(10**12) for x in channels),
        "channels must be distinct",
    )
    require(
        len({uid for uid, db in bindings.values()}) == len(bindings), "duplicate bot id"
    )
    require(position in ("before", "after"), "invalid link position")
    return SimpleNamespace(
        bindings=bindings,
        sources=sources,
        dest=dest,
        position=position,
        owner=int(os.environ["OWNER_ID"]),
    )


def command(store, cfg, text):
    args = text.split()
    require(args, "send private post links")
    cmd = args.pop(0).lower()
    if cmd == "/start":
        return "/filebot list • /queue • /preview • send 1–50 private channel links"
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
            require(binding and str(binding[1]) == args[2], "check CORNING_BINDINGS")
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
                    + "\nInspect DB and destination. Append retry only if not sent, or cancel to close."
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
    worker = Worker(client, store, cfg)

    async def notify(text):
        for offset in range(0, len(text), 3500):
            try:
                await client.send_message(
                    cfg.owner,
                    text[offset : offset + 3500],
                    disable_web_page_preview=True,
                )
            except errors.FloodWait as e:
                await asyncio.sleep(e.value)
                await client.send_message(
                    cfg.owner,
                    text[offset : offset + 3500],
                    disable_web_page_preview=True,
                )

    @client.on_message(
        filters.private & filters.user(cfg.owner) & filters.text & filters.incoming
    )
    async def handle(_, m):
        try:
            response = command(store, cfg, m.text)
        except Invalid as e:
            response = str(e)
        except Exception as e:
            response = type(e).__name__
        await notify(response)

    async def loop():
        while True:
            result = await worker.tick()
            if result:
                try:
                    await notify(result)
                except Exception as exc:
                    print("Notification failed:", type(exc).__name__, flush=True)
            await asyncio.sleep(1)

    async def health():
        while client.is_connected:
            (path / "heartbeat").write_text(str(time.time()))
            await asyncio.sleep(20)

    async with client:
        tasks = [asyncio.create_task(fn()) for fn in (loop, health, idle)]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            task.result()


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        asyncio.run(main())
    except Exception as e:
        print(
            "Startup/worker failed:",
            str(e) if isinstance(e, Invalid) else type(e).__name__,
        )
        raise SystemExit(1)
