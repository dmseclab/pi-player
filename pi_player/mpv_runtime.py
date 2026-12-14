"""Shared MPV catalog types, IPC helper and software renderer profile.

No scheduler, process owner, database initialization or experimental broker
dependency. The integrated API renderer is the single active control path.
"""
from __future__ import annotations

import json
import os
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path


class BrokerError(ValueError):
    """Reject unavailable platform, unauthorized peer, or unsafe media."""


@dataclass(frozen=True)
class MediaRecord:
    """Trusted catalog result, not caller-provided JSON or a path argument."""
    item_id: str
    filename: str
    playlist_revision: str
    enabled: bool
    video: bool


@dataclass
class OpenedMedia:
    """Caller owns this FD. It stays pinned to the opened inode until closed."""
    fd: int = field(repr=False)
    item_id: str
    playlist_revision: str
    owner_epoch: str = field(repr=False)
    inode: int
    device: int

    def close(self) -> None:
        if self.fd >= 0:
            fd, self.fd = self.fd, -1
            os.close(fd)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def read_reply(ipc: Path, command: list, *, deadline_seconds: float = 1.0) -> dict:
    """Ignore unsolicited events and read complete JSON lines until request 1."""
    deadline = time.monotonic() + deadline_seconds
    data = bytearray()
    def remaining():
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError("MPV IPC deadline exceeded")
        return seconds

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(remaining())
        client.connect(str(ipc))
        client.settimeout(remaining())
        client.sendall((json.dumps({"command": command, "request_id": 1}) + "\n").encode())
        while True:
            client.settimeout(remaining())
            packet = client.recv(4096)
            if not packet:
                break
            data.extend(packet)
            if len(data) > 65536:
                raise OSError("MPV IPC reply exceeded 64 KiB")
            while b"\n" in data:
                line, _, remainder = data.partition(b"\n")
                data = bytearray(remainder)
                try:
                    parsed = json.loads(line)
                except (ValueError, UnicodeError) as exc:
                    raise OSError("Invalid MPV IPC JSON") from exc
                if not isinstance(parsed, dict):
                    raise OSError("Invalid MPV IPC response shape")
                if type(parsed.get("request_id")) is int and parsed["request_id"] == 1:
                    remaining()  # A late response cannot turn a timed-out read into success.
                    return parsed
    raise OSError("No matching MPV IPC response before deadline")


def renderer_arguments(*, muted: bool, loop: bool) -> list[str]:
    """Single tested software-first profile; silent media avoids audio setup."""
    if type(muted) is not bool or type(loop) is not bool:
        raise ValueError("Invalid trusted MPV options")
    return [
        "--no-config", "--no-terminal", "--profile=fast",
        "--vo=gpu", "--gpu-api=opengl", "--gpu-context=wayland",
        "--hwdec=no", "--keep-open=no", "--fullscreen=yes",
        "--audio=no" if muted else "--mute=no",
        "--loop-file=inf" if loop else "--loop-file=no",
    ]
