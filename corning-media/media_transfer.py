"""Transfer accessible source media between Telegram accounts and verify its bytes."""

import asyncio
import hashlib
import mimetypes
import os
import re
import shutil
import stat
import tempfile
from pathlib import Path

from mapping import ALBUM, buttons, caption, media, require


def temp_prefix(session_directory):
    directory = str(Path(session_directory or ".").resolve()).encode()
    return "corning-" + hashlib.sha256(directory).hexdigest()[:16] + "-"


def clear_interrupted_downloads(session_directory):
    root = Path(tempfile.gettempdir())
    prefix = temp_prefix(session_directory)
    for pattern in (prefix + "transfer-*", prefix + "verify-*"):
        for path in root.glob(pattern):
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid():
                shutil.rmtree(path)


def file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


async def download(client, messages, directory, prefix, *, allow_protected=False):
    paths, digests = [], []
    for index, message in enumerate(messages):
        kind, item = media(message, allow_protected=allow_protected)
        original = getattr(item, "file_name", None) or ""
        suffix = Path(original.replace("\\", "/")).suffix
        if not re.fullmatch(r"\.[a-zA-Z0-9]{1,10}", suffix):
            suffix = mimetypes.guess_extension(
                getattr(item, "mime_type", "") or ""
            ) or {
                "photo": ".jpg",
                "video": ".mp4",
                "animation": ".mp4",
                "audio": ".mp3",
            }.get(kind, ".bin")
        path = str(Path(directory) / f"{prefix}-{index}{suffix}")
        actual = await client.download_media(message, file_name=path)
        require(actual and Path(actual).is_file(), "Media download failed")
        paths.append(actual)
        digests.append(await asyncio.to_thread(file_digest, actual))
    return paths, digests


def media_options(kind, item, message):
    options = {}
    if kind in ("photo", "video", "animation"):
        options["has_spoiler"] = bool(message.has_media_spoiler)
    if kind in ("video", "audio", "document", "animation"):
        name = getattr(item, "file_name", None)
        if name:
            options["file_name"] = os.path.basename(name.replace("\\", "/"))
    if kind in ("video", "animation"):
        options.update(
            duration=getattr(item, "duration", 0) or 0,
            width=getattr(item, "width", 0) or 0,
            height=getattr(item, "height", 0) or 0,
        )
    if kind == "audio":
        options.update(
            duration=getattr(item, "duration", 0) or 0,
            performer=getattr(item, "performer", None),
            title=getattr(item, "title", None),
        )
    return options


async def upload(client, chat, messages, paths, *, allow_source_protected=False):
    require(len(messages) == len(paths), "media count mismatch")
    if len(messages) == 1:
        message = messages[0]
        kind, item = media(message, allow_protected=allow_source_protected)
        method = getattr(client, "send_" + kind)
        fields = caption(message, "", "after")
        if kind == "document":
            fields["force_document"] = True
        return [
            await method(
                chat,
                paths[0],
                reply_markup=buttons(message),
                **fields,
                **media_options(kind, item, message),
            )
        ]
    parts = []
    for message, path in zip(messages, paths, strict=True):
        kind, item = media(message, allow_protected=allow_source_protected)
        require(kind in ALBUM, "unsupported album")
        parts.append(
            ALBUM[kind](
                path,
                **caption(message, "", "after"),
                **media_options(kind, item, message),
            )
        )
    return await client.send_media_group(chat, parts)


async def verify_hashes(client, messages, expected, prefix):
    require(len(messages) == len(expected), "uploaded media count mismatch")
    with tempfile.TemporaryDirectory(prefix=prefix + "verify-") as directory:
        _, actual = await download(client, messages, directory, "db")
        require(actual == expected, "Uploaded media differs from source; link blocked")
