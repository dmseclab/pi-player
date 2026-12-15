"""The live renderer must not pull the disconnected experimental control path."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENTS = {
    "mpv_broker", "mpv_broker_service", "mpv_fd_transport", "mpv_handoff",
    "mpv_handover", "mpv_lab_gate", "mpv_lab_probe", "mpv_lab_trial",
    "mpv_owner", "mpv_playback_bridge", "mpv_player", "mpv_process_evidence",
    "mpv_retirement", "mpv_scope_launcher", "mpv_supervisor", "mpv_wayland_switch",
}


class RuntimeBoundaryTests(unittest.TestCase):
    def test_active_modules_have_no_experimental_imports(self):
        for name in ("application", "mpv_lab_integration", "mpv_catalog", "mpv_runtime"):
            source = ROOT / "pi_player" / (name + ".py")
            for node in ast.walk(ast.parse(source.read_text())):
                if isinstance(node, ast.ImportFrom):
                    imported = (node.module or "").split(".")[-1]
                    self.assertNotIn(imported, EXPERIMENTS, str(source))
                    if node.module in (None, "pi_player"):
                        for alias in node.names:
                            self.assertNotIn(alias.name, EXPERIMENTS, str(source))
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[-1], EXPERIMENTS, str(source))


    def test_experimental_modules_and_stage_assets_absent(self):
        for name in EXPERIMENTS:
            self.assertFalse((ROOT/"pi_player"/(name+".py")).exists(),name)
        for name in ("pi-player-mpv-broker.lab.service","pi-player-mpv.sysusers.conf","stage-mpv-lab.py"):
            self.assertFalse((ROOT/"deploy"/name).exists(),name)
