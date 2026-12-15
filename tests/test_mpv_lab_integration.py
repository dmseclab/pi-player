"""Opt-in bridge contract tests, no real renderer or display operations."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from pi_player import mpv_lab_integration as lab

TOKEN = "a" * 64
ITEM = "12345678-1234-1234-1234-123456789012"
HEADERS = {"origin": lab.ORIGIN, "host": "127.0.0.1:8000",
           "cookie": f"{lab.SESSION_COOKIE}={TOKEN}"}
PATH = "/api/player/mpv-lab"


class LabIntegrationTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.add_api_websocket_route(PATH, lab.mpv_lab)
        self.client = TestClient(app, client=("127.0.0.1", 12345))
        self.stack = __import__("contextlib").ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(lab, "_lock", asyncio.Lock()))
        self.stack.enter_context(patch.object(lab, "_renderer", None))
        self.stack.enter_context(patch.object(lab, "any_mpv", return_value=False))
        self.token = self.stack.enter_context(patch.object(lab, "session_credential", return_value=TOKEN))
        self.renderer = MagicMock()
        self.renderer.inspect.return_value = "playing"
        self.renderer.retire.return_value = True
        self.factory = self.stack.enter_context(
            patch.object(lab, "LabRenderer", return_value=self.renderer))

    def connect(self):
        return self.client.websocket_connect(PATH, headers=HEADERS)

    def start(self, ws):
        ws.send_json({"action": "start", "item_id": ITEM})
        self.assertEqual(ws.receive_json(), {"state": "starting"})

    def test_disabled_by_default(self):
        self.token.return_value = None
        with self.assertRaises(WebSocketDisconnect):
            with self.connect() as ws:
                ws.send_json({"action":"start","item_id":ITEM})
                ws.receive_json()
        self.factory.assert_not_called()

    def test_stale_token_check_is_passive(self):
        for current in (None, "b"*64):
            self.token.return_value = current
            with self.connect() as ws:
                ws.send_json({"action":"check"})
                self.assertEqual(ws.receive_json(), {"state":"disabled","clean":True})
        self.factory.assert_not_called()

    def test_stale_token_does_not_retire_or_claim_clean(self):
        self.token.return_value = None
        with patch.object(lab, "_renderer", self.renderer):
            with self.connect() as ws:
                ws.send_json({"action":"check"})
                self.assertEqual(ws.receive_json(), {"state":"unknown","clean":False})
            self.renderer.retire.assert_not_called()

    def test_wrong_token_cannot_spawn(self):
        with self.client.websocket_connect(PATH, headers={**HEADERS, "cookie": f"{lab.SESSION_COOKIE}={'b'*64}"}) as ws:
            ws.send_json({"action": "start", "item_id": ITEM})
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()
        self.factory.assert_not_called()

    def test_remote_origin_rejected(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(PATH, headers={**HEADERS, "origin":"http://example.com"}):
                pass
        self.factory.assert_not_called()

    def test_check_does_not_spawn(self):
        with self.connect() as ws:
            ws.send_json({"action":"check"})
            self.assertEqual(ws.receive_json(), {"state":"clean","clean":True})
        self.factory.assert_not_called()

    def test_terminal_acknowledgements_release_lock_before_send(self):
        # A browser may open its next WebSocket as soon as it receives clean.
        # Assert at the actual send boundary, rather than relying on timing.
        from starlette.websockets import WebSocket
        original = WebSocket.send_json
        terminal_states = []

        async def checked_send(ws, data, *args, **kwargs):
            if "clean" in data and data.get("clean") is True:
                self.assertFalse(lab._lock.locked())
                terminal_states.append(data["state"])
            return await original(ws, data, *args, **kwargs)

        with patch.object(WebSocket, "send_json", checked_send):
            with self.connect() as ws:
                ws.send_json({"action":"check"})
                self.assertEqual(ws.receive_json(), {"state":"clean","clean":True})
                with self.connect() as playback:
                    self.start(playback)
                    playback.send_json({"action":"stop"})
                    self.assertEqual(playback.receive_json(), {"state":"cancelled","clean":True})
        self.assertEqual(terminal_states, ["clean", "cancelled"])
        self.factory.assert_called_once()

    def test_normal_playback_and_verified_completion(self):
        self.renderer.inspect.side_effect = ["playing", "completed"]
        with self.connect() as ws:
            self.start(ws)
            ws.send_json({"action":"ping"})
            self.assertEqual(ws.receive_json(), {"state":"playing"})
            ws.send_json({"action":"ping"})
            self.assertEqual(ws.receive_json(), {"state":"completed","clean":True})
        self.renderer.retire.assert_called()

    def test_explicit_stop(self):
        with self.connect() as ws:
            self.start(ws)
            ws.send_json({"action":"stop"})
            self.assertEqual(ws.receive_json(), {"state":"cancelled","clean":True})
        self.renderer.retire.assert_called()

    def test_failed_cleanup_quarantines(self):
        self.renderer.retire.return_value = False
        with self.connect() as ws:
            self.start(ws)
            ws.send_json({"action":"stop"})
            self.assertEqual(ws.receive_json(), {"state":"quarantined","clean":False})
        with self.connect() as ws:
            ws.send_json({"action":"check"})
            self.assertEqual(ws.receive_json(), {"state":"quarantined","clean":False})
        self.factory.assert_called_once()

    def test_launch_failure_falls_back_only_after_cleanup(self):
        self.renderer.stage = "spawn"
        self.renderer.launch.side_effect = OSError(13, "fixture secret must not be returned")
        with self.connect() as ws:
            ws.send_json({"action":"start","item_id":ITEM})
            self.assertEqual(ws.receive_json(), {"state":"fallback","clean":True,
                                                  "reason":"spawn:PermissionError:errno=13"})
        self.renderer.retire.assert_called()


class RendererTests(unittest.TestCase):
    def test_revoked_catalog_cancels(self):
        renderer = lab.LabRenderer(ITEM)
        renderer.proc = MagicMock()
        renderer.proc.returncode = None
        with patch.object(renderer, "child_exit", return_value=None), \
                patch.object(lab, "eligible", side_effect=ValueError("revoked")):
            self.assertEqual(renderer.inspect(), "cancelled")

    def test_group_is_signalled_before_reaping_even_if_leader_exited(self):
        renderer = lab.LabRenderer(ITEM)
        renderer.proc = MagicMock()
        renderer.proc.pid = 987654
        renderer.proc.returncode = None
        events = []
        def killpg(pid, sig):
            self.assertEqual(pid, renderer.proc.pid)
            events.append(sig)
            if sig == 0:
                raise ProcessLookupError()
        renderer.proc.wait.side_effect = lambda **kw: events.append("reap")
        with patch.object(renderer, "child_exit", return_value=SimpleNamespace(si_status=0)), \
                patch.object(lab.os, "killpg", side_effect=killpg), \
                patch.object(lab, "any_mpv", return_value=False):
            self.assertTrue(renderer.retire())
        self.assertEqual(events, [lab.signal.SIGTERM, lab.signal.SIGKILL, "reap", 0])

    def test_reaped_child_never_signals_unanchored_group(self):
        renderer = lab.LabRenderer(ITEM)
        renderer.proc = MagicMock()
        renderer.proc.pid = 987654
        renderer.proc.returncode = 0
        with patch.object(lab.os, "killpg", side_effect=ProcessLookupError) as signal_group, \
                patch.object(lab, "any_mpv", return_value=True):
            self.assertFalse(renderer.retire())
        signal_group.assert_called_once_with(987654, 0)

    def test_missing_child_ownership_fails_closed(self):
        renderer = lab.LabRenderer(ITEM)
        renderer.proc = MagicMock()
        renderer.proc.returncode = None
        with patch.object(renderer, "child_exit", side_effect=ChildProcessError), \
                patch.object(lab.os, "killpg") as signal_group:
            self.assertFalse(renderer.retire())
        signal_group.assert_not_called()

    def test_authorization_checks_origin_and_peer(self):
        ws = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers=HEADERS)
        with patch.object(lab, "session_credential", return_value=TOKEN):
            self.assertTrue(lab.authorized(ws, TOKEN))
            ws.client.host = "192.0.2.1"
            self.assertFalse(lab.authorized(ws, TOKEN))



class OwnedWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_launch_drains_before_cleanup(self):
        import threading
        entered = threading.Event()
        release = threading.Event()
        events = []
        lock = asyncio.Lock()

        def launch():
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test release not received")
            events.append("spawn")

        async def owner():
            async with lock:
                try:
                    await lab.owned_worker(launch)
                finally:
                    events.append("retire")

        task = asyncio.create_task(owner())
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            self.assertTrue(lock.locked())
            self.assertFalse(task.done())
            self.assertEqual(events, [])
        finally:
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        self.assertEqual(events, ["spawn", "retire"])
        self.assertFalse(lock.locked())



class HandlerCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_during_actual_handler_launch_retires_late_child(self):
        import json
        import threading
        from unittest.mock import AsyncMock
        entered = threading.Event()
        release = threading.Event()
        events = []
        lock = asyncio.Lock()
        renderer = MagicMock()
        def launch():
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test release not received")
            events.append("spawn")
        def retire():
            events.append("retire")
            return True
        renderer.launch.side_effect = launch
        renderer.retire.side_effect = retire
        ws = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"),
                             headers=HEADERS, cookies={lab.SESSION_COOKIE:TOKEN},
                             accept=AsyncMock(), close=AsyncMock(),
                             send_json=AsyncMock(), receive_text=AsyncMock(
                                 return_value=json.dumps({"action":"start","item_id":ITEM})))
        with patch.object(lab, "_lock", lock), patch.object(lab, "_renderer", None), \
                patch.object(lab, "session_credential", return_value=TOKEN), \
                patch.object(lab, "any_mpv", return_value=False), \
                patch.object(lab, "LabRenderer", return_value=renderer):
            task = asyncio.create_task(lab.mpv_lab(ws))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                task.cancel()
                await asyncio.sleep(0)
                self.assertTrue(lock.locked())
                self.assertIs(lab._renderer, renderer)
                self.assertEqual(events, [])
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 5)
            self.assertEqual(events, ["spawn", "retire"])
            self.assertIsNone(lab._renderer)
            self.assertFalse(lock.locked())


    async def test_cancelled_authenticated_check_commits_retirement(self):
        import threading
        from unittest.mock import AsyncMock
        for clean in (True, False):
            with self.subTest(clean=clean):
                entered, release = threading.Event(), threading.Event()
                renderer, lock = MagicMock(), asyncio.Lock()
                def retire():
                    entered.set()
                    if not release.wait(5):
                        raise TimeoutError("fixture")
                    return clean
                renderer.retire.side_effect = retire
                def socket():
                    return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"),
                        headers=HEADERS, cookies={lab.SESSION_COOKIE:TOKEN},
                        accept=AsyncMock(), close=AsyncMock(), send_json=AsyncMock(),
                        receive_text=AsyncMock(return_value='{"action":"check"}'))
                with patch.object(lab, "_lock", lock), patch.object(lab, "_renderer", renderer), \
                        patch.object(lab, "session_credential", return_value=TOKEN) as credential, \
                        patch.object(lab, "any_mpv", return_value=False):
                    task = asyncio.create_task(lab.mpv_lab(socket()))
                    try:
                        self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                        for _ in range(4):
                            task.cancel()
                            await asyncio.sleep(0)
                            self.assertTrue(lock.locked())
                            self.assertIs(lab._renderer, renderer)
                    finally:
                        release.set()
                        with self.assertRaises(asyncio.CancelledError):
                            await asyncio.wait_for(task, 5)
                    self.assertFalse(lock.locked())
                    self.assertIs(lab._renderer, None if clean else renderer)
                    credential.return_value = None
                    passive = socket()
                    await lab.mpv_lab(passive)
                    passive.send_json.assert_awaited_once_with(
                        {"state":"disabled" if clean else "unknown", "clean":clean})
                    renderer.retire.assert_called_once()


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.add_api_route("/api/player/mpv-bootstrap", lab.mpv_bootstrap, methods=["POST"])
        self.client = TestClient(app, client=("127.0.0.1", 12345))
        stack = __import__("contextlib").ExitStack()
        self.addCleanup(stack.close)
        self.root = stack.enter_context(patch.object(lab, "lab_token", return_value=TOKEN))
        stack.enter_context(patch.object(lab, "_session_token", None))
        stack.enter_context(patch.object(lab, "_session_root", None))
        self.unlink = stack.enter_context(patch.object(lab.Path, "unlink"))
        self.prerequisites = stack.enter_context(patch.object(lab, "mpv_prerequisites", return_value=True))

    def post(self, token=TOKEN, origin="null", host="127.0.0.1:8000", attempt=None):
        path="/api/player/mpv-bootstrap"
        if attempt is not None: path+="?attempt="+attempt
        return self.client.post(path, data={"token": token},
                                headers={"origin":origin,"host":host}, follow_redirects=False)

    def test_private_bootstrap_and_revocation(self):
        r = self.post()
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/player")
        self.assertNotIn(TOKEN, r.headers["set-cookie"])
        self.assertIn("HttpOnly", r.headers["set-cookie"])
        self.assertIn("SameSite=strict", r.headers["set-cookie"])
        self.assertEqual(lab.session_credential(), r.cookies[lab.SESSION_COOKIE])
        self.assertEqual(r.cookies[lab.MARKER_COOKIE], "1")
        self.root.return_value = None
        self.assertIsNone(lab.session_credential())
        self.root.return_value = TOKEN
        self.assertIsNone(lab.session_credential(), "revoked session must not revive")

    def test_wrong_origin_host_and_credential_do_not_issue_session(self):
        self.assertEqual(self.post(origin="https://example.com").status_code, 403)
        self.assertEqual(self.post(host="example.com").status_code, 403)
        self.assertNotIn("set-cookie", self.post(token="b"*64).headers)
        self.root.return_value = None
        self.assertNotIn("set-cookie", self.post().headers)
        self.assertIsNone(lab.session_credential())


    def test_missing_optional_renderer_does_not_issue_session(self):
        self.prerequisites.return_value = False
        response = self.post()
        self.assertEqual(response.status_code,303)
        self.assertNotIn("set-cookie",response.headers)
        self.assertIsNone(lab.session_credential())


    def test_rejected_local_attempt_consumes_form(self):
        self.post(origin="https://example.com")
        self.unlink.assert_not_called()
        self.post(token="b"*64)
        self.unlink.assert_called_once_with(missing_ok=True)
        self.assertIsNone(lab.session_credential())


    def test_bootstrap_redirect_correlates_accepted_and_rejected_navigation(self):
        attempt="a"*32
        for token in (TOKEN,"b"*64):
            response=self.post(token=token,attempt=attempt)
            self.assertEqual(response.status_code,303)
            expected="/player?startup_attempt="+attempt+("&mpv=off" if token!=TOKEN else "")
            self.assertEqual(response.headers["location"],expected)
        self.assertEqual(self.post(attempt="invalid").headers["location"],"/player")
        self.assertEqual(self.post(token="b"*64).headers["location"],"/player?mpv=off")
