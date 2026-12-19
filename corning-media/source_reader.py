"""Resolve sources only through the authorized Telegram user account."""

from pyrogram import enums, errors

from mapping import Invalid, require


class SourceReader:
    def __init__(self, client):
        self.client = client

    async def resolve(self, channel_id):
        require(
            self.client and self.client.is_connected and self.client.is_initialized,
            "User account is not logged in; use /login",
        )
        try:
            try:
                chat = await self.client.get_chat(channel_id)
            except (errors.ChannelInvalid, errors.PeerIdInvalid):
                # Refresh only the current account's dialogs; never guess another channel ID.
                found = False
                async for dialog in self.client.get_dialogs():
                    if dialog.chat.id == channel_id:
                        found = True
                        break
                require(found, "Logged-in user cannot access this source channel")
                chat = await self.client.get_chat(channel_id)
            require(
                chat.id == channel_id and chat.type == enums.ChatType.CHANNEL,
                "Source channel ID does not match",
            )
            require(
                not chat.has_protected_content, "Source channel has content protection"
            )
            member = await self.client.get_chat_member(channel_id, "me")
            require(
                member.status
                in (
                    enums.ChatMemberStatus.OWNER,
                    enums.ChatMemberStatus.ADMINISTRATOR,
                    enums.ChatMemberStatus.MEMBER,
                    enums.ChatMemberStatus.RESTRICTED,
                ),
                "Logged-in user is not a member of this source channel",
            )
            if member.status == enums.ChatMemberStatus.RESTRICTED:
                require(
                    member.is_member,
                    "Logged-in user is not a member of this source channel",
                )
            async for _ in self.client.get_chat_history(channel_id, limit=1):
                break
            return chat
        except (
            errors.AuthKeyUnregistered,
            errors.SessionRevoked,
            errors.SessionExpired,
        ) as exc:
            raise Invalid("User session expired; use /logout then /login") from exc
        except (errors.FloodWait, errors.InternalServerError):
            raise
        except errors.RPCError as exc:
            raise Invalid("Logged-in user cannot access this source channel") from exc
