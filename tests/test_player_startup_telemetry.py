"""Local player startup correlation, without device contact or a real service."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from fastapi import HTTPException
from pi_player import playback_monitor as monitor


class StartupTelemetryTests(unittest.TestCase):
    def test_only_successful_local_playlist_report_acknowledges_attempt(self):
        local=SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"))
        remote=SimpleNamespace(client=SimpleNamespace(host="192.0.2.10"))
        attempt="a"*32
        with patch.object(monitor,"_startup_attempt",None), \
             patch.object(monitor,"_runtime",dict(monitor._runtime)), \
             patch.object(monitor,"_last_seen",None), \
             patch.object(monitor,"snapshot",return_value={"stalled":False,"heartbeat_age_seconds":0}):
            monitor.report(monitor.Report(event="heartbeat",startup_attempt=attempt),local)
            self.assertIsNone(monitor.watchdog_status()["startup_attempt"])
            with self.assertRaises(HTTPException):
                monitor.report(monitor.Report(event="playlist_ok",startup_attempt=attempt),remote)
            self.assertIsNone(monitor.watchdog_status()["startup_attempt"])
            monitor.report(monitor.Report(event="playlist_ok",startup_attempt=attempt),local)
            self.assertEqual(monitor.watchdog_status()["startup_attempt"],attempt)
