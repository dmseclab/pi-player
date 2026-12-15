# PP23 — 15 December 2026

Removed the following dormant source and prototype-only test/staging files together, after the PP08 runtime decoupling and Scotty's independent removal rehearsal. These files remain in the pinned history at `a2a2166300fd79ba3ef6f7c9e359ebe27d9ceec5`.

- `pi_player/mpv_broker.py`
- `pi_player/mpv_broker_service.py`
- `pi_player/mpv_fd_transport.py`
- `pi_player/mpv_handoff.py`
- `pi_player/mpv_handover.py`
- `pi_player/mpv_lab_gate.py`
- `pi_player/mpv_lab_probe.py`
- `pi_player/mpv_lab_trial.py`
- `pi_player/mpv_owner.py`
- `pi_player/mpv_playback_bridge.py`
- `pi_player/mpv_player.py`
- `pi_player/mpv_process_evidence.py`
- `pi_player/mpv_retirement.py`
- `pi_player/mpv_scope_launcher.py`
- `pi_player/mpv_supervisor.py`
- `pi_player/mpv_wayland_switch.py`
- `tests/test_mpv_accounts.py`
- `tests/test_mpv_broker.py`
- `tests/test_mpv_broker_service.py`
- `tests/test_mpv_fd_transport.py`
- `tests/test_mpv_handoff.py`
- `tests/test_mpv_handover.py`
- `tests/test_mpv_lab_gate.py`
- `tests/test_mpv_lab_probe.py`
- `tests/test_mpv_lab_trial.py`
- `tests/test_mpv_owner.py`
- `tests/test_mpv_playback_bridge.py`
- `tests/test_mpv_process_evidence.py`
- `tests/test_mpv_retirement.py`
- `tests/test_mpv_scope_launcher.py`
- `tests/test_mpv_staging.py`
- `tests/test_mpv_supervisor.py`
- `tests/test_mpv_wayland_switch.py`
- `tests/test_mpv_player.py`
- `deploy/pi-player-mpv-broker.lab.service`
- `deploy/pi-player-mpv.sysusers.conf`
- `deploy/stage-mpv-lab.py`

Retained and retargeted IPC tests (fragmented/invalid replies), renderer profile, catalog and WAL checks. Added actual LabRenderer tests for FD lifetime and catalog/media change, symlink refusal, failed spawn cleanup, readiness/EOF, IPC loss/stall and repeated active handler cancellation. Retain bootstrap, process ownership/quarantine, browser, updater and build identity tests. The active API and single browser scheduler remain unchanged.

Historical experimental documents are evidence only; see current consolidation and acceptance matrix. This is checkout-only cleanup. The 14 December lab unit inventory did not show a staged broker unit; other sites and separately installed staging files have not been inventoried. Do not delete deployed host services/accounts as part of this source change. Main and Construction remain frozen. Independent PP24 review and physical gates remain outstanding.
