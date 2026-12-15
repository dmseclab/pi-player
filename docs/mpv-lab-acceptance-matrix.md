# Pi Player — corrected-candidate laboratory acceptance matrix

15 December 2026. Development candidate only. The historical November prototype matrix is preserved in Git at a2a2166. This matrix is not deployment authorization. Main and Construction remain frozen; network commissioning is separately on HOLD. Use the approved laboratory appliance only after the operator authorizes the exact candidate and verifies recovery access. Do not run commissioning tests.

## Preflight and evidence

1. Pin the reviewed commit and record the source artifact hash, installed source/runtime, OS/kernel, renderer versions, boot time, service identities, package availability, temperature, throttling, memory, disk and NTP. Preserve original 20-day soak evidence separately.
2. Confirm known-good private application/data backups, restore rehearsal and adequate disk space. Verify that mutable data/log paths are separate from executable code. Retire the legacy lab opt-in under operator control before upgrade; no credential bytes in logs, arguments or screenshots.
3. Confirm exact expected tty1 state, API/timers and network isolation before changing anything. Verify the actual root-controlled helper/code ownership and application fingerprint after maintenance.

## Acceptance scenarios

| Gate | Physical checks | Required result |
|---|---|---|
| PP11 Chromium only | MPV absent/off; clean boot, image, PDF, embedded/direct websites, video, playlist changes/expiry | First frame and existing behavior; no MPV dependency or second scheduler |
| PP11 optional MPV | Explicit provisioning and protected opt-in; file-origin POST, WS cookie, muted non-looping fit MP4 up to 64 MiB | No secret in argv, URL, ordinary logs or leftover form; unsupported media stays Chromium |
| PP11 display transitions | Observe first frame, EOF, longest intended clips, consecutive clips, return to image/PDF/website/ineligible video | One visible renderer; natural display restoration |
| PP12 lifecycle faults | Stop/edit/expiry during startup/inspection/retirement, deleted/replaced/corrupt asset, decoder crash/hang, IPC loss, API/kiosk/compositor restart, revocation/rotation | Verified retirement before fallback; no residual process/group/IPC; unknown state quarantined |
| PP12 bootstrap failure | Missing dependencies, rejected/unreachable POST, consumed POST with lost redirect, early browser exit, stale acknowledgement, uncertain browser inventory, legacy marker, control endpoint unavailable | Matching startup acknowledgement or bounded Chromium-only fallback after verified retirement; no abandoned credential file or duplicate renderer; never weaken quarantine |
| PP13 installation and upgrade | Disposable clean supported image, real APT, malformed or absent opt-in with optional package source unavailable, root-controlled executable tree and helper stage, API fingerprint, data and scheduling integrity | No manual missing-package fix, correct source identity and readable assets |
| PP13 recovery | Automatic and manual paired rollback, failed tty1 restart, repeated restore failure, headless fixture | Expected unit restored, actual display witnessed, data/checksums restored, timers resume only after acceptance checks; operator API available if kiosk recovery fails |
| PP14 soak | Reboot corrected candidate, repeated mixed-media transitions and at least 24 hours of operation with visual checkpoints | Stable counters/thermals/memory/disk; adequate journal coverage; no unexplained stall or renderer overlap |

Actual HDMI/Wayland presentation is not proven by IPC progress, window inventory, a green CI run or an active systemd unit. Record positive visual observations and journal coverage. A failed check is not authorization to clear quarantine or use a live production device. PP24 independent validation precedes these gates; PP15–16 documentation and explicit release decision follow them.
