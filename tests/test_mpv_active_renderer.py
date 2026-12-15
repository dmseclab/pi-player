"""Exercise the actual active renderer without launching media or contacting a device."""
import asyncio
import hashlib
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pi_player import mpv_lab_integration as lab
from pi_player.mpv_runtime import BrokerError, MediaRecord

ITEM="12345678-1234-1234-1234-123456789012"
TOKEN="a"*64


class ActiveRendererTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.file=self.root/"fixture.mp4"
        self.file.write_bytes(b"fixture media")
        self.grant=SimpleNamespace(
            record=MediaRecord(ITEM,self.file.name,"rev",True,True),
            revision="rev",size_bytes=self.file.stat().st_size,
            checksum_sha256=hashlib.sha256(self.file.read_bytes()).hexdigest())
        self.renderer=lab.LabRenderer(ITEM)

    def launch(self, *, grants=None, spawn=None):
        with patch.object(lab,"mpv_prerequisites",return_value=True), \
                patch.object(lab,"any_mpv",return_value=False), \
                patch.object(lab,"graphical_env",return_value={"XDG_RUNTIME_DIR":str(self.root)}), \
                patch.object(lab,"ASSET_DIR",self.root), \
                patch.object(lab,"eligible",side_effect=grants or [self.grant,self.grant]), \
                patch.object(lab.subprocess,"Popen",side_effect=spawn) as popen:
            try:
                self.renderer.launch()
            except Exception:
                self.assertTrue(self.renderer.proc is None)
                raise
            return popen

    def test_open_fd_pinned_through_spawn_and_closed_by_parent(self):
        captured=[]
        def spawn(args,**kw):
            self.assertTrue(kw["start_new_session"])
            self.assertTrue(kw["close_fds"])
            self.assertEqual(len(kw["pass_fds"]),1)
            fd=kw["pass_fds"][0]
            captured.append(fd)
            self.assertEqual(args[-1],f"/proc/self/fd/{fd}")
            self.assertEqual(os.pread(fd,64,0),b"fixture media")
            self.assertIn("--hwdec=no",args)
            return MagicMock()
        self.launch(spawn=spawn)
        self.assertEqual(len(captured),1)
        with self.assertRaises(OSError):
            os.fstat(captured[0])
        self.renderer.directory.cleanup()

    def test_changed_grant_and_replaced_media_refused_before_spawn(self):
        with self.assertRaisesRegex(ValueError,"Catalog changed"):
            self.launch(grants=[self.grant,object()])
        self.file.write_bytes(b"changed media")
        with self.assertRaises(BrokerError):
            self.launch()
        self.assertIsNone(self.renderer.proc)
        self.assertIsNone(self.renderer.directory)

    def test_symlink_asset_refused(self):
        self.file.unlink()
        other=self.root/"other";other.write_bytes(b"fixture media")
        self.file.symlink_to(other)
        with self.assertRaises(OSError):
            self.launch()
        self.assertIsNone(self.renderer.proc)

    def test_spawn_failure_removes_private_ipc_directory_after_retire(self):
        def fail(*args,**kwargs):
            raise OSError("fixture")
        with self.assertRaises(OSError):
            self.launch(spawn=fail)
        path=Path(self.renderer.directory.name)
        self.assertTrue(path.is_dir())
        with patch.object(lab,"any_mpv",return_value=False):
            self.assertTrue(self.renderer.retire())
        self.assertFalse(path.exists())

    def inspect(self, pos, eof, now, *, window=True, exited=None):
        self.renderer.proc=MagicMock()
        self.renderer.proc.returncode=None
        self.renderer.grant=self.grant
        with patch.object(self.renderer,"child_exit",return_value=exited), \
                patch.object(lab,"eligible",return_value=self.grant), \
                patch.object(lab.time,"monotonic",return_value=now), \
                patch.object(self.renderer,"property",side_effect=[pos,eof]), \
                patch.object(lab.subprocess,"run",return_value=SimpleNamespace(
                    stdout=self.renderer.app_id+": fixture" if window else "")):
            return self.renderer.inspect()

    def test_progress_and_window_required_before_eof(self):
        self.renderer.started=0
        self.assertEqual(self.inspect(0,False,1),"starting")
        self.assertEqual(self.inspect(1,False,2,window=False),"starting")
        self.assertEqual(self.inspect(2,False,3),"playing")
        self.assertEqual(self.inspect(2,True,4),"completed")
        self.assertEqual(self.inspect(None,None,5,exited=SimpleNamespace(si_status=0)),"fallback")

    def test_no_progress_and_ipc_loss_are_not_completion(self):
        self.renderer.started=0
        self.assertEqual(self.inspect(0,True,1),"fallback")
        self.assertEqual(self.inspect(None,None,31),"fallback")
        self.renderer.last_pos=0
        self.assertEqual(self.inspect(1,False,32),"playing")
        self.assertEqual(self.inspect(None,None,48),"fallback")
        with patch.object(lab,"read_reply",side_effect=TimeoutError):
            self.assertIsNone(self.renderer.property("time-pos"))


class ActiveHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_repeated_cancel_during_inspection_and_terminal_retirement(self):
        for phase in ("inspect","retire"):
            with self.subTest(phase=phase):
                entered,release=threading.Event(),threading.Event()
                lock=asyncio.Lock()
                renderer=MagicMock()
                def block(result):
                    entered.set()
                    if not release.wait(5):
                        raise TimeoutError("fixture")
                    return result
                renderer.inspect.side_effect=(lambda:block("completed")) if phase=="inspect" else (lambda:"completed")
                renderer.retire.side_effect=(lambda:block(True)) if phase=="retire" else (lambda:True)
                def ws_for(messages):
                    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"),
                        headers={"host":"127.0.0.1:8000","origin":lab.ORIGIN},
                        cookies={lab.SESSION_COOKIE:TOKEN},accept=AsyncMock(),close=AsyncMock(),
                        send_json=AsyncMock(),receive_text=AsyncMock(side_effect=messages))
                ws=ws_for([json.dumps({"action":"start","item_id":ITEM}),'{"action":"ping"}'])
                with patch.object(lab,"_lock",lock),patch.object(lab,"_renderer",None), \
                        patch.object(lab,"session_credential",return_value=TOKEN) as auth, \
                        patch.object(lab,"any_mpv",return_value=False), \
                        patch.object(lab,"LabRenderer",return_value=renderer):
                    task=asyncio.create_task(lab.mpv_lab(ws))
                    try:
                        self.assertTrue(await asyncio.to_thread(entered.wait,2))
                        for _ in range(4):
                            task.cancel();await asyncio.sleep(0)
                            self.assertTrue(lock.locked())
                            self.assertIs(lab._renderer,renderer)
                    finally:
                        release.set()
                        with self.assertRaises(asyncio.CancelledError):
                            await asyncio.wait_for(task,5)
                    self.assertIsNone(lab._renderer)
                    self.assertFalse(lock.locked())
                    renderer.retire.assert_called_once()
                    auth.return_value=None
                    passive=ws_for(['{"action":"check"}'])
                    await lab.mpv_lab(passive)
                    passive.send_json.assert_awaited_once_with({"state":"disabled","clean":True})
