"""Bounded IPC tests retained from the historical adapter; no renderer launch."""
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from pi_player.mpv_runtime import read_reply


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix IPC required")
class IpcTests(unittest.TestCase):
    def test_events_and_fragmented_reply(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ipc.sock"
            ready = threading.Event()
            def serve():
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                    server.bind(str(path))
                    server.listen(1)
                    ready.set()
                    conn, _ = server.accept()
                    with conn:
                        conn.recv(4096)
                        conn.sendall(b'{"event":"start-file"}\n')
                        conn.sendall(b'{"request_id":1,"error":"success",')
                        time.sleep(0.01)
                        conn.sendall(b'"data":3.5}\n')
            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            self.assertTrue(ready.wait(2))
            reply = read_reply(path, ["get_property", "time-pos"])
            self.assertEqual(reply["data"], 3.5)
            thread.join(2)

    def test_invalid_non_object_reply(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ipc.sock"
            ready = threading.Event()
            def serve():
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                    server.bind(str(path))
                    server.listen(1)
                    ready.set()
                    conn, _ = server.accept()
                    with conn:
                        conn.recv(4096)
                        conn.sendall(b'42\n')
            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            self.assertTrue(ready.wait(2))
            with self.assertRaises(OSError):
                read_reply(path, ["get_property", "time-pos"])
            thread.join(2)


if __name__ == "__main__":
    unittest.main()
