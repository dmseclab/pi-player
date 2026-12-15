# PP25–PP26 — 15 December 2026

Addresses the two remaining PP24 findings against 8c7584d. No new service, account, scheduler, asset store or commissioning change.

- PP25: the local bootstrap carries a random non-secret attempt identifier, echoed in the player redirect. The existing report/watchdog telemetry acknowledges it after a valid playlist response. Form consumption alone never completes startup. Fifteen bounded polls (up to one second HTTP time plus one second sleep each, with separate bounded process retirement) precede fallback. The same initial browser must still be running. A rejected bootstrap and a timed-out fallback disable new MPV starts while preserving existing cleanup/quarantine. Unknown Chromium inventory is not empty. Direct-display configurations bypass this optional handshake. The correlation is not authentication or proof of physical frames.
- PP26: normal installation and update require explicit PI_PLAYER_MPV_DEPS=1 to provision the optional bundle. Malformed or dangling activation paths no longer trigger optional APT. Legacy opt-in and manual rollback guards remain. Missing prerequisites continue to prevent MPV startup.
- Regression coverage: consumed/no-navigation and early exit, unreachable and acknowledged startup, stale acknowledgement, direct display, unknown/residual inventory, rejected redirect, frontend playlist correlation, local telemetry and fallback cleanup; default/invalid/dangling activation paths and explicit package provisioning failure before downtime.

Physical acceptance remains required, especially real Chromium navigation, cookies and cleanup, actual display, root-controlled ownership, paired rollback and mixed-playlist soak. Main/Construction frozen. Network commissioning HOLD. No device contact.
