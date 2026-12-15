"""Explicitly opted-in same-account MP4 renderer; pending physical acceptance.

One WebSocket owns one playback, and closing it retires the renderer. The
existing API service owns the child, so systemd also cleans its service cgroup
on API restart. This is not a separate-UID security boundary or proof of
physical presentation; the operator must verify those lab acceptance gates.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import os
import re
import signal
import secrets
import stat
import subprocess
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import Request, WebSocket, WebSocketDisconnect
from fastapi.responses import RedirectResponse, Response

from .config import ASSET_DIR
from .db import db, get_setting
from .main import app
from .mpv_catalog import lookup_video, check_opened_media
from .mpv_runtime import BrokerError, OpenedMedia, read_reply, renderer_arguments

LOG = logging.getLogger('uvicorn.error')
LAUNCH_STAGES = frozenset({'inventory', 'wayland', 'catalog', 'asset-open',
                           'asset-checksum', 'catalog-recheck', 'ipc-directory',
                           'spawn', 'supervision'})


def failure_reason(stage, exc):
    stage = stage if isinstance(stage, str) and stage in LAUNCH_STAGES else 'control'
    kind = type(exc).__name__
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,63}', kind):
        kind = 'Error'
    errno = getattr(exc, 'errno', None)
    return f'{stage}:{kind}' + (f':errno={errno}' if type(errno) is int else '')
TOKEN_PATH = Path("/etc/pi-player/mpv-token")
SESSION_COOKIE = "pi-player-mpv-session"
MARKER_COOKIE = "pi-player-mpv-enabled"
CONTROL_PATH = "/api/player/mpv-lab"
_session_token = None
_session_root = None
ORIGIN = "http://127.0.0.1:8000"
MAX_LAB_BYTES = 64 * 1024 * 1024
LEASE_SECONDS = 12
_lock = asyncio.Lock()
_renderer = None


def lab_token():
    """Root-owned explicit opt-in; no token means no renderer access."""
    try:
        if os.geteuid() == 0:
            return None
        parent = TOKEN_PATH.parent.stat(follow_symlinks=False)
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != 0 or parent.st_mode & 0o022:
            return None
        fd = os.open(TOKEN_PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                    or stat.S_IMODE(info.st_mode) not in (0o400, 0o440, 0o600, 0o640)
                    or info.st_nlink != 1 or info.st_size > 65):
                return None
            value = os.read(fd, 66).decode("ascii").strip()
            return value if re.fullmatch("[a-f0-9]{64}", value) else None
        finally:
            os.close(fd)
    except (OSError, UnicodeError, AttributeError):
        return None


def mpv_prerequisites():
    """Match the actual binaries used by the active renderer."""
    return all(os.access(path, os.X_OK) for path in ("/usr/bin/mpv", "/usr/bin/wlrctl"))


def session_credential():
    """Only the server-issued session, bound to the still-current root opt-in."""
    global _session_token, _session_root
    current = lab_token()
    if (current is None or _session_root is None or _session_token is None
            or not hmac.compare_digest(current, _session_root)):
        # Once revocation is observed, restoring the old file cannot revive
        # its browser session. A fresh explicit bootstrap is required.
        _session_token = _session_root = None
        return None
    return _session_token


@app.post("/api/player/mpv-bootstrap")
async def mpv_bootstrap(request: Request):
    """Private file-origin POST from the kiosk launcher; no URL credentials.

    The root token never becomes a browser cookie. Local session credentials
    are ephemeral, HttpOnly, path scoped and invalid on API restart or opt-out.
    Same-UID/local-host trust is explicit; this is not OS identity separation.
    """
    global _session_token, _session_root
    if (request.client is None or request.client.host != "127.0.0.1"
            or request.headers.get("host") != "127.0.0.1:8000"
            or request.headers.get("origin") != "null"):
        return Response(status_code=403, headers={"Cache-Control": "no-store"})
    attempt = request.query_params.get("attempt", "")
    destination = "/player"
    if re.fullmatch(r"[a-f0-9]{32}", attempt):
        destination += "?startup_attempt=" + attempt
    # A rejected POST must not select MPV using a marker left by a prior
    # successful browser session. The fallback still checks renderer cleanup.
    rejected = destination + ("&" if "?" in destination else "?") + "mpv=off"
    response = RedirectResponse(rejected, status_code=303, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})
    try:
        expected = lab_token()
        if expected is None or not mpv_prerequisites():
            return response
        if request.headers.get("content-type", "").split(";")[0] != "application/x-www-form-urlencoded":
            return response
        raw = bytearray()
        try:
            async for chunk in request.stream():
                if len(raw) + len(chunk) > 256:
                    return response
                raw.extend(chunk)
            fields = parse_qs(raw.decode("ascii"), strict_parsing=True, max_num_fields=1)
            supplied = fields.get("token", [""])[0]
        except (ValueError, UnicodeError):
            return response
        if (set(fields) != {"token"} or not re.fullmatch("[a-f0-9]{64}", supplied)
                or not hmac.compare_digest(expected, supplied)
                or lab_token() != expected):
            return response
        response.headers["location"] = destination
        _session_token = secrets.token_hex(32)
        _session_root = expected
        response.set_cookie(SESSION_COOKIE, _session_token, httponly=True,
                            samesite="strict", path=CONTROL_PATH)
        # Non-secret hint only; backend authorization is independent of it.
        response.set_cookie(MARKER_COOKIE, "1", samesite="strict", path="/player")
        return response
    finally:
        # A legitimate local attempt consumes the form even when rejected.
        # If the request cannot reach us, the launcher's deadline removes it.
        try:
            (Path("/run/user") / str(os.geteuid()) / "pi-player-mpv-bootstrap.html").unlink(missing_ok=True)
        except OSError:
            LOG.warning("MPV bootstrap file cleanup unavailable")


def authorized(ws, supplied):
    expected = session_credential()
    return (expected is not None and type(supplied) is str
            and len(supplied) == 64 and ws.client is not None
            and ws.client.host == "127.0.0.1"
            and ws.headers.get("origin") == ORIGIN
            and ws.headers.get("host") == "127.0.0.1:8000"
            and hmac.compare_digest(expected, supplied))


def eligible(item_id):
    with db() as conn:
        if get_setting(conn, "setup_required", "0") == "1":
            raise ValueError("Setup incomplete")
        grant = lookup_video(conn, item_id, asset_root=str(ASSET_DIR),
                             now=datetime.now().astimezone())
    if (not grant.muted or grant.loop or grant.display_mode != "fit"
            or not grant.record.filename.endswith(".mp4")
            or grant.size_bytes > MAX_LAB_BYTES):
        raise ValueError("Outside initial laboratory video profile")
    return grant


def graphical_env():
    uid = os.geteuid()
    runtime = Path("/run/user") / str(uid)
    display = runtime / "wayland-0"
    if (runtime.stat().st_uid != uid or runtime.stat().st_mode & 0o077
            or not stat.S_ISSOCK(display.stat().st_mode)
            or display.stat().st_uid != uid):
        raise OSError("Trusted Wayland session unavailable")
    return {**os.environ, "XDG_RUNTIME_DIR": str(runtime),
            "WAYLAND_DISPLAY": "wayland-0",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=" + str(runtime / "bus")}


def any_mpv():
    """Conservative appliance UID inventory, including manual test processes."""
    result = subprocess.run(["/usr/bin/pgrep", "-u", str(os.geteuid()), "-x", "mpv"],
                            capture_output=True, timeout=2)
    if result.returncode not in (0, 1):
        raise OSError("MPV inventory unavailable")
    return result.returncode == 0


class LabRenderer:
    def __init__(self, item_id):
        self.item_id = item_id
        self.grant = None
        self.proc = None
        self.directory = None
        self.ipc = None
        self.app_id = "pi-player-mpv-" + uuid.uuid4().hex
        self.env = None
        self.started = time.monotonic()
        self.last_pos = None
        self.last_progress = None
        self.progressed = False
        self.stage = 'inventory'

    def launch(self):
        if not mpv_prerequisites():
            raise OSError("Optional MPV prerequisites unavailable")
        if any_mpv():
            raise RuntimeError("Another MPV process exists")
        self.stage = 'wayland'
        self.env = graphical_env()
        self.stage = 'catalog'
        grant = eligible(self.item_id)
        self.stage = 'asset-open'
        root = os.open(ASSET_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fd = os.open(grant.record.filename,
                         os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                         dir_fd=root)
        finally:
            os.close(root)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Not a regular asset")
            media = OpenedMedia(fd, self.item_id, grant.revision, "", info.st_ino, info.st_dev)
            self.stage = 'asset-checksum'
            check_opened_media(media, grant)
            self.stage = 'catalog-recheck'
            if eligible(self.item_id) != grant:
                raise ValueError("Catalog changed")
            self.stage = 'ipc-directory'
            self.directory = tempfile.TemporaryDirectory(prefix="pi-player-mpv-",
                                                          dir=self.env["XDG_RUNTIME_DIR"])
            self.ipc = Path(self.directory.name) / "control.sock"
            args = ["/usr/bin/mpv", *renderer_arguments(muted=True, loop=False),
                    "--keep-open=yes", "--keep-open-pause=yes", "--load-scripts=no",
                    "--ytdl=no", "--osc=no", "--input-default-bindings=no",
                    "--input-vo-keyboard=no", "--demuxer-lavf-format=mov",
                    "--demuxer-lavf-o=protocol_whitelist=file",
                    "--wayland-app-id=" + self.app_id,
                    "--input-ipc-server=" + str(self.ipc), "--",
                    "/proc/self/fd/" + str(fd)]
            self.stage = 'spawn'
            self.proc = subprocess.Popen(args, env=self.env, pass_fds=(fd,),
                                         close_fds=True, start_new_session=True,
                                         stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.grant = grant
            self.started = time.monotonic()
            self.stage = 'supervision'
        finally:
            os.close(fd)

    def property(self, name):
        try:
            reply = read_reply(self.ipc, ["get_property", name], deadline_seconds=0.5)
            return reply.get("data") if reply.get("error") == "success" else None
        except (OSError, ValueError, TimeoutError):
            return None

    def child_exit(self):
        # Observe without reaping: the exact child PID anchors the process
        # group identity until retirement has finished signalling it.
        return os.waitid(os.P_PID, self.proc.pid,
                         os.WEXITED | os.WNOHANG | os.WNOWAIT)

    def inspect(self):
        if self.proc is None or self.proc.returncode is not None:
            LOG.warning("Lab MPV child exited before completion")
            return "fallback"
        exited = self.child_exit()
        if exited is not None:
            LOG.warning("Lab MPV child exited before completion: status=%s",
                        exited.si_status)
            return "fallback"
        try:
            if eligible(self.item_id) != self.grant:
                return "cancelled"
        except (BrokerError, ValueError):
            return "cancelled"
        now = time.monotonic()
        pos = self.property("time-pos")
        if type(pos) in (float, int) and math.isfinite(pos) and pos >= 0:
            if self.last_pos is not None and pos >= self.last_pos + 0.05:
                self.last_progress = now
            if self.last_pos is None or pos >= self.last_pos + 0.05:
                self.last_pos = pos
        if self.last_progress is not None and not self.progressed:
            windows = subprocess.run(["/usr/bin/wlrctl", "toplevel", "list"],
                                     env=self.env, capture_output=True, text=True,
                                     timeout=2, check=True)
            self.progressed = any(line.startswith(self.app_id + ":")
                                  for line in windows.stdout.splitlines())
        if self.property("eof-reached") is True:
            return "completed" if self.progressed else "fallback"
        if not self.progressed:
            return "fallback" if now - self.started >= 30 else "starting"
        if now - self.last_progress >= 15:
            return "fallback"
        return "playing"

    def retire(self):
        """Retire the owned process group before reaping its identity anchor.

        Never signal an unanchored group or an unrelated MPV from inventory.
        A surviving or unverified group stays quarantined.
        """
        try:
            if self.proc is not None:
                pid = self.proc.pid
                if self.proc.returncode is None:
                    # waitid proves this is still our child, including a zombie.
                    # No poll()/wait() may reap it before the final group signal.
                    self.child_exit()
                    try:
                        os.killpg(pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    deadline = time.monotonic() + 3
                    while self.child_exit() is None and time.monotonic() < deadline:
                        time.sleep(0.05)
                    # Even an exited leader can leave descendants in its group.
                    # The unreaped leader still anchors the numeric identity.
                    try:
                        os.killpg(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    self.proc.wait(timeout=3)
                # After reaping, inventory only: never signal this numeric group
                # again, because its identity is no longer anchored.
                deadline = time.monotonic() + 2
                while True:
                    try:
                        os.killpg(pid, 0)
                    except ProcessLookupError:
                        break
                    if time.monotonic() >= deadline:
                        return False
                    time.sleep(0.05)
            if any_mpv():
                return False
            if self.directory is not None:
                self.directory.cleanup()
                self.directory = None
            return True
        except (OSError, subprocess.SubprocessError):
            return False


async def owned_worker(fn, *, completed=None):
    """Drain a blocking worker before relinquishing its ownership.

    Cancelling an await of to_thread does not stop the running thread.
    """
    task = asyncio.create_task(asyncio.to_thread(fn))
    try:
        result = await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled() and task.exception() is None and completed is not None:
            completed(task.result())
        raise
    if completed is not None:
        completed(result)
    return result


async def retire():
    global _renderer
    try:
        if _renderer is None:
            return not await asyncio.to_thread(any_mpv)
        renderer = _renderer

        def commit_retirement(clean):
            global _renderer
            # The caller still owns the lock, even during cancellation.
            # Never clear an uncertain or different renderer.
            if clean is True and _renderer is renderer:
                _renderer = None

        return await owned_worker(renderer.retire, completed=commit_retirement)
    except Exception as exc:
        LOG.warning("Lab MPV cleanup unverified: %s", type(exc).__name__)
        return False


async def read_message(ws, timeout):
    raw = await asyncio.wait_for(ws.receive_text(), timeout)
    if len(raw) > 1024:
        raise ValueError("Oversized lab message")
    body = json.loads(raw)
    if type(body) is not dict:
        raise ValueError("Invalid lab message")
    return body


@app.websocket(CONTROL_PATH)
async def mpv_lab(ws: WebSocket):
    global _renderer
    if (ws.client is None or ws.client.host != "127.0.0.1"
            or ws.headers.get("origin") != ORIGIN
            or ws.headers.get("host") != "127.0.0.1:8000"):
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        first = await read_message(ws, 3)
        action_label = first.get("action")
        action_label = action_label if action_label in ("start", "check") else "invalid"
        valid_token = authorized(ws, ws.cookies.get(SESSION_COOKIE))
        action = first.get("action")
        # An obsolete credential may request only a passive clean observation.
        # It must not cancel playback, retire a renderer or launch anything.
        if not valid_token and action != "check":
            LOG.warning("Lab MPV request rejected: action=%s", action_label)
            await ws.close(code=1008)
            return
        if action not in ("start", "check"):
            raise ValueError("Unknown action")
        if set(first) != ({"action", "item_id"} if action == "start"
                          else {"action"}):
            raise ValueError("Invalid fields")
        if action == "start":
            item = first.get("item_id")
            LOG.info("Lab MPV start request: item=%s", item if isinstance(item, str) and re.fullmatch(r"[0-9a-f-]{36}", item) else "invalid")
        if _lock.locked():
            LOG.warning("Lab MPV request busy: action=%s", action)
            await ws.send_json({"state": "busy", "clean": False})
            return
        terminal = None
        async with _lock:
            try:
                if action == "check" and not authorized(ws, ws.cookies.get(SESSION_COOKIE)):
                    clean = _renderer is None and not await owned_worker(any_mpv)
                    terminal = {"state": "disabled" if clean else "unknown", "clean": clean}
                elif not authorized(ws, ws.cookies.get(SESSION_COOKIE)):
                    terminal = {"state": "unknown", "clean": False}
                elif not await retire():
                    terminal = {"state": "quarantined", "clean": False}
                elif action == "check":
                    terminal = {"state": "clean", "clean": True}
                else:
                    if type(first["item_id"]) is not str or len(first["item_id"]) != 36:
                        raise ValueError("Invalid item")
                    _renderer = LabRenderer(first["item_id"])
                    await owned_worker(_renderer.launch)
                    LOG.info("Lab MPV renderer launched")
                    await ws.send_json({"state": "starting"})
                    lease = time.monotonic() + LEASE_SECONDS
                    last_state = "starting"
                    while True:
                        try:
                            msg = await read_message(ws, 1)
                            if msg == {"action": "stop"}:
                                state = "cancelled"
                                break
                            if msg != {"action": "ping"}:
                                raise ValueError("Invalid playback message")
                            lease = time.monotonic() + LEASE_SECONDS
                        except asyncio.TimeoutError:
                            pass
                        if time.monotonic() >= lease or not authorized(ws, ws.cookies.get(SESSION_COOKIE)):
                            state = "fallback"
                            break
                        state = await owned_worker(_renderer.inspect)
                        if state not in ("starting", "playing"):
                            break
                        if state != last_state or state == "playing":
                            await ws.send_json({"state": state})
                        last_state = state
                    clean = await retire()
                    terminal = {"state": state if clean else "quarantined", "clean": clean}
            except WebSocketDisconnect:
                LOG.info("Lab MPV client disconnected: action=%s", action)
            except Exception as exc:
                reason = failure_reason(getattr(_renderer, "stage", None), exc)
                LOG.warning("Lab MPV failed: %s", reason)
                clean = await retire() if valid_token and action == "start" else False
                terminal = {"state": "fallback" if clean else "quarantined",
                            "clean": clean, "reason": reason}
            finally:
                # On disconnect or cancellation, retire while still owning the lock.
                # A completed check/retirement needs no second inventory pass.
                if terminal is None and valid_token and action == "start":
                    await retire()
        # The client may immediately start its next request on receiving a
        # terminal response. Release ownership before acknowledging cleanup.
        if terminal is not None:
            await ws.send_json(terminal)
    except (WebSocketDisconnect, asyncio.TimeoutError, ValueError, RuntimeError) as exc:
        LOG.warning("Lab MPV request ended before completion: %s", type(exc).__name__)
    finally:
        try:
            await ws.close()
        except (RuntimeError, WebSocketDisconnect):
            pass
