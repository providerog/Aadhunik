import asyncio
import tempfile
import traceback
from pathlib import Path

from pyrogram import enums, errors

from mapping import Invalid, fingerprint, identity, link_for, require, send
from media_transfer import download, temp_prefix, upload, verify_hashes
from source_reader import SourceReader


class Worker:
    def __init__(self, client, store, config, user_session=None):
        self.tg, self.store, self.cfg = client, store, config
        self.user_session = user_session

    def source_client(self):
        client = self.user_session.client if self.user_session else None
        return client if client and client.is_initialized else self.tg

    async def check_source(self, channel):
        source = self.source_client()
        if source is not self.tg:
            return await SourceReader(source).resolve(channel)
        try:
            chat = await self.tg.get_chat(channel)
            require(
                chat.id == channel and chat.type == enums.ChatType.CHANNEL,
                "expected source channel",
            )
            require(
                not chat.has_protected_content,
                "protected source requires a connected user account; use /login",
            )
            try:
                await self.admin(channel, "me", False)
            except Invalid as exc:
                raise Invalid(
                    "Source inaccessible to bot. Connect your user account with /login."
                ) from exc
            return chat
        except (
            errors.ChannelPrivate,
            errors.ChannelInvalid,
            errors.PeerIdInvalid,
            errors.UserNotParticipant,
            errors.Forbidden,
        ) as exc:
            raise Invalid(
                "Source inaccessible to bot. Connect your user account with /login."
            ) from exc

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
        await self.check_source(j["src"])
        for cid in (j["db"], j["dest"]):
            chat = await self.tg.get_chat(cid)
            require(
                chat.id == cid and chat.type == enums.ChatType.CHANNEL,
                "expected channel",
            )
            if cid == j["db"]:
                require(not chat.has_protected_content, "protected channel")
            await self.admin(cid, "me")
        bot = await self.admin(j["db"], j["uid"])
        require(
            bot.is_bot
            and bot.id == j["uid"]
            and (bot.username or "").lower() == j["bot"],
            "Corning identity mismatch",
        )

    async def source(self, j):
        source = self.source_client()
        try:
            first = await source.get_messages(j["src"], j["mid"], replies=0)
        except (
            errors.AuthKeyUnregistered,
            errors.SessionRevoked,
            errors.SessionExpired,
        ) as exc:
            raise Invalid("User session expired; use /logout then /login") from exc
        except (errors.FloodWait, errors.InternalServerError):
            raise
        except errors.RPCError as exc:
            raise Invalid("Logged-in account cannot read the source post") from exc
        allow_protected = source is not self.tg
        identity([first], j["src"], allow_protected=allow_protected)
        require(first.id == j["mid"])
        items = [first]
        if first.media_group_id:
            try:
                items = sorted(
                    await source.get_media_group(j["src"], first.id), key=lambda m: m.id
                )
            except (
                errors.AuthKeyUnregistered,
                errors.SessionRevoked,
                errors.SessionExpired,
            ) as exc:
                raise Invalid("User session expired; use /logout then /login") from exc
            except (errors.FloodWait, errors.InternalServerError):
                raise
            except errors.RPCError as exc:
                raise Invalid("Logged-in account cannot read the source album") from exc
            require(
                2 <= len(items) <= 10
                and all(m.media_group_id == first.media_group_id for m in items),
                "incomplete album",
            )
        members = [m.id for m in items]
        require(first.id in members and len(set(members)) == len(items))
        digest = fingerprint(items, j["src"], allow_protected=allow_protected)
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

    async def write(self, j, items, publish=False, media_messages=None):
        field, chat = ("published", j["dest"]) if publish else ("uploads", j["db"])
        self.store.save(j, "Publishing" if publish else "Uploading")
        try:
            sent = await send(
                self.tg,
                chat,
                items,
                j["link"] if publish else "",
                j["position"],
                media_messages=media_messages,
                allow_source_protected=self.source_client() is not self.tg,
            )
        except (Invalid, errors.FloodWait, errors.BadRequest, errors.Forbidden):
            self.store.save(j, "Processing", "send rejected")
            raise
        expected = (
            identity(media_messages, j["db"])
            if media_messages is not None
            else identity(
                items, j["src"], allow_protected=self.source_client() is not self.tg
            )
        )
        require(identity(sent, chat) == expected)
        ids = [m.id for m in sent]
        require(ids == sorted(set(ids)) and min(ids) > 0)
        j[field] = ids
        self.store.save(
            j, "Published" if publish else "Processing", uploaded=not publish
        )

    async def upload_from_user(self, j, items):
        require(self.source_client() is not self.tg, "User account is not connected")
        prefix = temp_prefix(getattr(self.user_session, "directory", None))
        with tempfile.TemporaryDirectory(prefix=prefix + "transfer-") as directory:
            paths, hashes = await download(
                self.source_client(), items, directory, "source", allow_protected=True
            )
            j["transfer_hashes"] = hashes
            self.store.save(j, "Uploading")
            try:
                sent = await upload(
                    self.tg, j["db"], items, paths, allow_source_protected=True
                )
            except (Invalid, errors.FloodWait, errors.BadRequest, errors.Forbidden):
                j.pop("transfer_hashes", None)
                self.store.save(j, "Processing", "upload rejected")
                raise
            uploaded_identity = identity(sent, j["db"])
            require(
                len(uploaded_identity) == len(items)
                and [item[0] for item in uploaded_identity]
                == [
                    item[0] for item in identity(items, j["src"], allow_protected=True)
                ],
                "uploaded media type mismatch",
            )
            ids = [message.id for message in sent]
            require(ids == sorted(set(ids)) and min(ids) > 0, "invalid uploaded IDs")
            j["uploads"] = ids
            j["uploaded_identity"] = uploaded_identity
            self.store.save(j, "Processing", uploaded=True)

    async def step(self, j):
        await self.check(j)
        items = await self.source(j)
        if not j["uploads"]:
            require(not j["link"] and not j.get("approved"))
            j.pop("transfer_hashes", None)
            j.pop("uploaded_identity", None)
            try:
                await self.write(j, items)
            except errors.BadRequest:
                if self.source_client() is self.tg:
                    raise
                await self.upload_from_user(j, items)
        self.store.receipt(j)
        ids = j["uploads"]
        stored = await self.tg.get_messages(j["db"], ids, replies=0)
        require([m.id for m in stored] == ids)
        if j.get("transfer_hashes") is not None:
            require(identity(stored, j["db"]) == j.get("uploaded_identity"))
            await verify_hashes(
                self.tg,
                stored,
                j["transfer_hashes"],
                temp_prefix(getattr(self.user_session, "directory", None)),
            )
        else:
            require(
                identity(stored, j["db"])
                == identity(
                    items, j["src"], allow_protected=self.source_client() is not self.tg
                )
            )
        token, url = link_for(j["bot"], j["db"], ids)
        if j["link"]:
            require((token, url) == (j["token"], j["link"]))
        else:
            j.update(token=token, link=url)
        if j.get("approved"):
            await self.write(j, items, True, media_messages=stored)
            return
        self.store.save(j, "Processing")
        await send(
            self.tg,
            self.cfg.owner,
            items,
            url,
            j["position"],
            media_messages=stored,
            allow_source_protected=self.source_client() is not self.tg,
        )
        self.store.save(j, "Link generated")

    async def recover_upload(self, j, ids):
        require(
            j["status"] == "Uncertain" and not j["uploads"] and not j["link"]
            and not j.get("approved") and j.get("digest"),
            "Only an unverified database upload can be recovered this way",
        )
        # Validate the exact Corning range before even fetching candidate messages.
        link_for(j["bot"], j["db"], ids)
        await self.check(j)
        items = await self.source(j)
        require(len(ids) == len(items), "DB message count must match the source post")
        stored = await self.tg.get_messages(j["db"], ids, replies=0)
        require([m.id for m in stored] == ids, "DB message IDs mismatch")
        actual = identity(stored, j["db"])
        groups = {m.media_group_id for m in stored}
        require(
            len(groups) == 1 and ((None in groups) == (len(ids) == 1)),
            "DB album membership mismatch",
        )
        require(
            [str(m.caption or "") for m in stored] == [str(m.caption or "") for m in items],
            "DB captions differ from the source",
        )
        self.store.check_recovery(
            j, ids, [int(m.date.timestamp()) if m.date else None for m in stored]
        )
        expected = identity(items, j["src"], allow_protected=self.source_client() is not self.tg)
        if j.get("transfer_hashes") is not None:
            require([x[0] for x in actual] == [x[0] for x in expected], "DB media type mismatch")
            await verify_hashes(
                self.tg, stored, j["transfer_hashes"],
                temp_prefix(getattr(self.user_session, "directory", None)),
            )
            j["uploaded_identity"] = actual
        else:
            require(actual == expected, "DB media identity mismatch")
        j["uploads"] = ids
        self.store.save(j, "Queued", "Verified DB upload; preparing preview", uploaded=True)
        return summary(j)

    async def run_job(self, j):
        self.store.save(j, "Processing")
        for attempt in range(4):
            try:
                await self.step(j)
                break
            except Exception as exc:  # noqa: BLE001 - keep queue alive and sanitize errors
                reason = str(exc) if isinstance(exc, Invalid) else type(exc).__name__
                if isinstance(exc, TypeError):
                    frame = traceback.extract_tb(exc.__traceback__)[-1]
                    reason += f" ({Path(frame.filename).name}:{frame.lineno}, {frame.name})"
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
