import asyncio
from pyrogram import enums, errors
from mapping import Invalid, require, fingerprint, identity, link_for, send


class Worker:
    def __init__(self, client, store, config):
        self.tg, self.store, self.cfg = client, store, config

    async def admin(self, chat, user, write=True):
        member = await self.tg.get_chat_member(chat, user)
        require(
            member.status == enums.ChatMemberStatus.ADMINISTRATOR
            and (not write or member.privileges.can_post_messages),
            "missing channel admin rights",
        )
        return member.user

    async def check(self, j):
        require(
            j["src"] in self.cfg.sources and j["dest"] == self.cfg.dest,
            "route disabled",
        )
        require(
            self.cfg.bindings.get(j["bot"]) == [j["uid"], j["db"]], "untrusted database"
        )
        for cid in (j["src"], j["db"], j["dest"]):
            chat = await self.tg.get_chat(cid)
            require(
                chat.id == cid and chat.type == enums.ChatType.CHANNEL,
                "expected channel",
            )
            if cid != j["dest"]:
                require(not chat.has_protected_content, "protected channel")
            await self.admin(cid, "me", cid != j["src"])
        bot = await self.admin(j["db"], j["uid"])
        require(
            bot.is_bot
            and bot.id == j["uid"]
            and (bot.username or "").lower() == j["bot"],
            "Corning identity mismatch",
        )

    async def source(self, j):
        first = await self.tg.get_messages(j["src"], j["mid"], replies=0)
        identity([first], j["src"])
        require(first.id == j["mid"])
        items = [first]
        if first.media_group_id:
            items = sorted(
                await self.tg.get_media_group(j["src"], first.id), key=lambda m: m.id
            )
            require(
                2 <= len(items) <= 10
                and all(m.media_group_id == first.media_group_id for m in items),
                "incomplete album",
            )
        members = [m.id for m in items]
        require(first.id in members and len(set(members)) == len(items))
        digest = fingerprint(items, j["src"])
        require(j.get("digest", digest) == digest, "source changed")
        if len(items) > 1:
            for other in self.store.find(
                "Queued", "Failed", "Uncertain", "Published", "Link generated"
            ):
                if (
                    other["id"] != j["id"]
                    and other["src"] == j["src"]
                    and other["dest"] == j["dest"]
                    and set(other["members"]).intersection(members)
                    and (other["id"] < j["id"] or other.get("digest"))
                ):
                    raise Invalid(f"duplicate album #{other['id']}")
        j.update(members=members, digest=digest)
        return items

    async def write(self, j, items, publish=False):
        field, chat = ("published", j["dest"]) if publish else ("uploads", j["db"])
        self.store.save(j, "Publishing" if publish else "Uploading")
        try:
            sent = await send(
                self.tg, chat, items, j["link"] if publish else "", j["position"]
            )
        except (Invalid, errors.FloodWait, errors.BadRequest, errors.Forbidden):
            self.store.save(j, "Processing", "send rejected")
            raise
        require(identity(sent, chat) == identity(items, j["src"]))
        ids = [m.id for m in sent]
        require(ids == sorted(set(ids)) and min(ids) > 0)
        j[field] = ids
        self.store.save(
            j, "Published" if publish else "Processing", uploaded=not publish
        )

    async def step(self, j):
        await self.check(j)
        items = await self.source(j)
        if not j["uploads"]:
            require(not j["link"] and not j.get("approved"))
            await self.write(j, items)
        self.store.receipt(j)
        ids = j["uploads"]
        stored = await self.tg.get_messages(j["db"], ids, replies=0)
        require(
            [m.id for m in stored] == ids
            and identity(stored, j["db"]) == identity(items, j["src"])
        )
        token, url = link_for(j["bot"], j["db"], ids)
        if j["link"]:
            require((token, url) == (j["token"], j["link"]))
        else:
            j.update(token=token, link=url)
        if j.get("approved"):
            await self.write(j, items, True)
            return
        self.store.save(j, "Processing")
        await send(self.tg, self.cfg.owner, items, url, j["position"])
        self.store.save(j, "Link generated")

    async def run_job(self, j):
        self.store.save(j, "Processing")
        for attempt in range(4):
            try:
                await self.step(j)
                break
            except Exception as exc:
                reason = str(exc) if isinstance(exc, Invalid) else type(exc).__name__
                if j["status"] in ("Uploading", "Publishing"):
                    self.store.save(j, "Uncertain", j["status"] + ": " + reason)
                    break
                transient = isinstance(
                    exc, (errors.FloodWait, errors.InternalServerError, OSError)
                )
                if not transient or attempt == 3:
                    self.store.save(j, "Failed", reason)
                    break
                self.store.save(j, "Processing", reason)
                await asyncio.sleep(
                    exc.value if isinstance(exc, errors.FloodWait) else 2**attempt
                )
        return summary(j)

    async def tick(self):
        if self.store.get("paused"):
            return
        jobs = self.store.find("Queued", "Link generated")
        if jobs and jobs[0]["status"] == "Queued":
            return await self.run_job(jobs[0])


def summary(j):
    text = f"#{j['id']} {j['status']} @{j['bot']} → {j['dest']} {j['reason']}"
    if j["status"] == "Link generated":
        text += f"\n{j['link']}\n/confirm {j['id']} or /queue cancel"
    return text
