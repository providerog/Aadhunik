import asyncio
import importlib.util
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from utils import maintenance


def load_downloader():
    handlers = []
    def register(event):
        def decorator(fn):
            handlers.append(fn)
            return fn
        return decorator
    client = NS(on=register)
    modules = {
        'yt_dlp':NS(), 'requests':NS(), 'aiohttp':NS(), 'aiofiles':NS(),
        'devgagantools':NS(fast_upload=AsyncMock()),
        'mutagen.id3':NS(ID3=object,TIT2=object,TPE1=object,COMM=object,APIC=object),
        'mutagen.mp3':NS(MP3=object),
        'utils.func':NS(get_video_metadata=AsyncMock(),screenshot=AsyncMock()),
        'config':NS(YT_COOKIES='',INSTA_COOKIES=''),
        'shared_client':NS(client=client,app=NS()),
    }
    with patch.dict(sys.modules, modules):
        spec = importlib.util.spec_from_file_location('download_under_test','plugins/ytdl.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module, handlers


class DownloadMaintenanceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        maintenance.end_work(('download',11))
        maintenance.end_update()

    async def test_update_waits_for_audio_and_video_downloads(self):
        for index, command, method in [(0,'/adl','process_audio'),(1,'/dl','process_video')]:
            with self.subTest(command=command):
                module, handlers = load_downloader()
                entered, release = asyncio.Event(), asyncio.Event()
                async def process(*args,**kwargs):
                    entered.set()
                    await release.wait()
                setattr(module,method,AsyncMock(side_effect=process))
                event=NS(sender_id=11,message=NS(text=command+' https://example.invalid/a'),reply=AsyncMock())
                task=asyncio.create_task(handlers[index](event))
                await asyncio.wait_for(entered.wait(),1)
                self.assertFalse(maintenance.begin_update())
                release.set()
                await task
                self.assertTrue(maintenance.begin_update())
                maintenance.end_update()
                module.thread_pool.shutdown(wait=True)

    async def test_download_cannot_start_during_update(self):
        module, handlers = load_downloader()
        self.assertTrue(maintenance.begin_update())
        event=NS(sender_id=11,message=NS(text='/dl https://example.invalid/a'),reply=AsyncMock())
        await handlers[1](event)
        self.assertIn('update',event.reply.await_args.args[0])
        module.thread_pool.shutdown(wait=True)


if __name__ == '__main__':
    unittest.main()
