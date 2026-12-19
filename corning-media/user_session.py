"""Owner-controlled Telegram user session for reading authorized sources."""

import asyncio
import base64
import os
import re
import tempfile
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pyrogram import Client, errors, raw
from pyrogram.session import Auth, Session

from mapping import Invalid, require


class UserSession:
    def __init__(self, directory, api_id, api_hash):
        self.directory = Path(directory)
        self.api_id = api_id
        self.api_hash = api_hash
        self.client = None
        self.stage = None
        self.phone = None
        self.code_hash = None
        self.deadline = 0
        key = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=None,
            info=b"corning-media/source-session/v1",
        ).derive(api_hash.encode("utf-8"))
        self.cipher = Fernet(base64.urlsafe_b64encode(key))

    @property
    def session_file(self):
        return self.directory / "source-user.session.enc"

    def make_client(self, session_string=None):
        return Client(
            "source-user",
            api_id=self.api_id,
            api_hash=self.api_hash,
            in_memory=True,
            session_string=session_string,
            workers=1,
            no_updates=True,
            sleep_threshold=0,
        )

    async def close(self):
        try:
            if self.client:
                if self.client.is_initialized:
                    await self.client.stop()
                elif self.client.is_connected:
                    await self.client.disconnect()
        finally:
            self.client = None
            self.stage = self.phone = self.code_hash = None
            self.deadline = 0

    def forget_files(self):
        self.session_file.unlink(missing_ok=True)

    async def save_session(self):
        session = await self.client.export_session_string()
        encrypted = self.cipher.encrypt(session.encode("utf-8"))
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=self.directory, prefix="session-", delete=False
            ) as temp:
                temp_path = temp.name
                os.fchmod(temp.fileno(), 0o600)
                temp.write(encrypted)
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp_path, self.session_file)
        finally:
            if temp_path and os.path.exists(temp_path):
                os.unlink(temp_path)

    async def activate(self):
        me = await self.client.get_me()
        require(me and not me.is_bot, "A Telegram user account is required")
        self.client.me = me
        await self.client.initialize()
        try:
            await self.save_session()
        except Exception as exc:
            await self.close()
            raise Invalid("Unable to save user session securely") from exc
        self.stage = self.phone = self.code_hash = None
        self.deadline = 0
        return "User account connected. You can use /source add."

    async def restore(self):
        if not self.session_file.is_file():
            return False
        try:
            os.chmod(self.session_file, 0o600)
            session = self.cipher.decrypt(self.session_file.read_bytes()).decode(
                "utf-8"
            )
            self.client = self.make_client(session)
            authorized = await self.client.connect()
            if not authorized:
                await self.close()
                return False
            await self.activate()
            return True
        except (
            errors.AuthKeyUnregistered,
            errors.SessionRevoked,
            errors.SessionExpired,
        ):
            await self.close()
            self.forget_files()
            return False
        except (InvalidToken, UnicodeDecodeError):
            await self.close()
            return False
        except Exception:  # noqa: BLE001 - don't prevent bot startup or leak session details
            await self.close()
            return False

    async def begin(self):
        if self.client and self.client.is_initialized and self.client.is_connected:
            return "User account already connected."
        await self.close()
        self.client = self.make_client()
        try:
            authorized = await self.client.connect()
            if authorized:
                return await self.activate()
            self.stage = "phone"
            self.deadline = time.monotonic() + 300
            return (
                "Bot chats are not end-to-end encrypted. Use only your own trusted bot and server. "
                "Send your phone number with country code, e.g. +12345678900. /login cancel stops login."
            )
        except (
            errors.AuthKeyUnregistered,
            errors.SessionRevoked,
            errors.SessionExpired,
        ) as exc:
            await self.close()
            self.forget_files()
            raise Invalid("User session expired; use /login again") from exc
        except Exception:
            await self.close()
            raise

    async def begin_qr(self):
        if self.client and self.client.is_initialized and self.client.is_connected:
            return "User account already connected."
        await self.close()
        self.client = self.make_client()
        # The login token confirmation arrives as an update before initialization.
        self.client.no_updates = False
        try:
            if await self.client.connect():
                self.client.no_updates = True
                return await self.activate()
            self.stage = "qr"
            self.deadline = time.monotonic() + 300
            return "Preparing QR login. Use /login cancel to stop."
        except Exception:
            await self.close()
            raise

    async def qr_exchange(self):
        """Use Telegram's QR login protocol without printing the login token."""
        require(self.stage == "qr", "No QR login in progress")
        require(
            time.monotonic() <= self.deadline,
            "QR login expired; use /login qr again",
        )
        try:
            result = await self.client.session.invoke(
                raw.functions.auth.ExportLoginToken(
                    api_id=self.api_id, api_hash=self.api_hash, except_ids=[]
                )
            )
            if isinstance(result, raw.types.auth.LoginTokenMigrateTo):
                await self.client.session.stop()
                await self.client.storage.dc_id(result.dc_id)
                await self.client.storage.auth_key(
                    await Auth(
                        self.client,
                        await self.client.storage.dc_id(),
                        await self.client.storage.test_mode(),
                    ).create()
                )
                self.client.session = Session(
                    self.client,
                    await self.client.storage.dc_id(),
                    await self.client.storage.auth_key(),
                    await self.client.storage.test_mode(),
                )
                await self.client.session.start()
                result = await self.client.session.invoke(
                    raw.functions.auth.ImportLoginToken(token=result.token)
                )
            if isinstance(result, raw.types.auth.LoginToken):
                return result
            require(
                isinstance(result, raw.types.auth.LoginTokenSuccess),
                "Unexpected QR login response",
            )
            require(
                result.authorization.user and not result.authorization.user.bot,
                "A Telegram user account is required",
            )
            await self.client.storage.user_id(result.authorization.user.id)
            await self.client.storage.is_bot(False)
            self.client.no_updates = True
            return await self.activate()
        except errors.SessionPasswordNeeded:
            self.stage = "password"
            self.client.no_updates = True
            return "Two-step verification is enabled. Send your password."

    async def wait_for_qr_update(self, expires):
        """Wait for Telegram's confirmation update or for the token to expire."""
        remaining_login = self.deadline - time.monotonic()
        require(remaining_login > 0, "QR login expired; use /login qr again")
        timeout = min(expires - time.time(), remaining_login)
        if timeout <= 0:
            await asyncio.sleep(1)
            return
        end = time.monotonic() + timeout
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            try:
                update, _, _ = await asyncio.wait_for(
                    self.client.dispatcher.updates_queue.get(), remaining
                )
            except TimeoutError:
                return
            if isinstance(update, raw.types.UpdateLoginToken):
                return

    async def reply(self, text):
        require(self.stage is not None, "Use /login first")
        if time.monotonic() > self.deadline:
            await self.close()
            raise Invalid("Login expired; use /login again")
        try:
            if self.stage == "phone":
                phone = text.strip()
                require(
                    re.fullmatch(r"\+[1-9][0-9]{6,14}", phone), "Invalid phone number"
                )
                sent = await self.client.send_code(phone)
                self.phone, self.code_hash, self.stage = (
                    phone,
                    sent.phone_code_hash,
                    "code",
                )
                return "Send the Telegram login code. /login cancel stops login."
            if self.stage == "code":
                code = text.strip()
                require(re.fullmatch(r"[0-9]{3,10}", code), "Invalid login code format")
                try:
                    await self.client.sign_in(self.phone, self.code_hash, code)
                except errors.SessionPasswordNeeded:
                    self.stage = "password"
                    return "Two-step verification is enabled. Send your password."
                return await self.activate()
            require(self.stage == "password", "Invalid login state")
            await self.client.check_password(text)
            return await self.activate()
        except errors.PhoneCodeInvalid as exc:
            raise Invalid("Invalid login code; try again") from exc
        except errors.PhoneCodeExpired as exc:
            await self.close()
            raise Invalid(
                "Telegram rejected the expired login code. "
                "Try /login qr or request a new code with /login."
            ) from exc
        except errors.PasswordHashInvalid as exc:
            raise Invalid("Incorrect two-step password; try again") from exc

    async def logout(self):
        if self.client and self.client.is_initialized:
            try:
                await self.client.log_out()
            finally:
                self.client = None
        else:
            await self.close()
        self.forget_files()
        self.stage = self.phone = self.code_hash = None
        self.deadline = 0
        return "User account disconnected."
