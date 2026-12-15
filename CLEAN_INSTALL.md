# Pi Player — Clean Raspberry Pi installation and acceptance

**Scope:** Fresh Raspberry Pi 4 with a newly imaged, 64-bit Raspberry Pi OS / Debian 13 (trixie) environment. Tested production reference: Raspberry Pi 4, 32 GB SD, labwc / Wayland. This checklist describes the installation contract; a new-card acceptance run is still required before declaring the installer fully validated.

## Before installation

1. Use a **new SD image**, not a cloned office-Pi card. Enable SSH for a bootstrap administrator with sudo access during initial imaging. Keep the new Pi on a trusted, restricted staging LAN.
2. Supply network connectivity for Debian packages, Python dependencies and GitHub access (or prepare an approved internal mirror/proxy). Do not disable TLS certificate verification.
3. Give each device a **unique hostname** in Raspberry Pi Imager (e.g. `pi-player-lab`). The installer preserves this hostname; the First-Time Setup wizard displays it and permits an administrator-selected change. Avoid duplicate hostnames on the network.
4. After SSH access, complete **Step 1 — Configure / confirm NTP server** below. For South African deployment, use `Africa/Johannesburg`; verify clock synchronization before installation.
5. Do **not** copy `/var/lib/pi-player`, `/etc/pi-player/environment`, support credentials, SSH keys, or uploaded operational media from another Pi. Each new appliance must have a unique secret, user credentials, and its own assets.

## Step 1 after first SSH login — Configure / confirm NTP server

**Complete this before `apt`, GitHub clone, or Pi Player installation.** An incorrect date can cause HTTPS certificate validation failures and incorrect Scheduled/Recurring playback windows. Use an **approved, reachable NTP server for the deployment site**; do not put site-specific addresses in this public repository.

On a fresh Raspberry Pi OS Lite image:

```bash
timedatectl status
timedatectl timesync-status || true
```

Configure the site-provided NTP address, substituting its actual IP or DNS name for the placeholder:

```bash
NTP_SERVER="<approved-ntp-server>"
sudo timedatectl set-timezone Africa/Johannesburg
sudo install -d -m 0755 /etc/systemd/timesyncd.conf.d
printf '[Time]\nNTP=%s\nFallbackNTP=\n' "$NTP_SERVER" | sudo tee /etc/systemd/timesyncd.conf.d/50-pi-player.conf >/dev/null
sudo systemctl restart systemd-timesyncd.service
timedatectl status
timedatectl timesync-status
```

**Acceptance:** `System clock synchronized: yes`, the expected local date/time and timezone, and the intended NTP server shown in `timedatectl timesync-status`. If synchronization remains `no`, inspect `journalctl -u systemd-timesyncd -n 30 --no-pager` and validate DNS, routing and UDP/123 reachability to the approved NTP server. Do not proceed with time-sensitive deployment until synchronization is verified.

## Install from current main

On the fresh Pi, signed in as the bootstrap administrator:

```bash
sudo apt-get update
sudo apt-get install -y git ca-certificates curl
git clone --branch main --single-branch https://github.com/dmseclab/pi-player.git
cd pi-player
git status --short --branch
# Bootstrap uses this checked-out Git branch by default.
sudo -E env PI_PLAYER_APPLIANCE=1 PI_PLAYER_USER="$USER" bash bootstrap-install.sh
```

**Branch selection:** Bootstrap installs the Git branch checked out in the directory containing `bootstrap-install.sh`. To choose a branch explicitly, set `PI_PLAYER_BRANCH=<branch>`. It prints the selected source branch. Verify that branch before installation; old bootstrap scripts defaulted to `main`, even when launched from a different checked-out branch.

The installer preserves the OS hostname and provisions `pi-player` as the internal kiosk user; the initial SSH/bootstrap user remains separate. Installation copies application code to `/opt/pi-player-rk`, persistent data to `/var/lib/pi-player`, and service logs to `/var/log/pi-player`.

**Important:** Do not execute this install command on an existing production appliance without separately reviewing backup and update impact. Use `deploy/update.sh` for upgrades.

## First-time configuration

1. Check local health: `curl --noproxy '*' -fsS http://127.0.0.1:8000/api/health`.
2. In a browser on the staging LAN, open `http://<pi-ip>:8000/`. The First-Time Setup wizard should appear.
3. Temporary bootstrap web credentials are `pi` / `pi`. **Use them only on the isolated staging LAN, immediately complete setup, and never leave the appliance exposed in this state.**
4. Configure a unique permanent web administrator, final hostname, and optionally an NTP server. If an NTP server is already configured, the wizard prepopulates it; leaving the field blank preserves OS time settings. The temporary `pi` / `pi` web credentials authorize this one-time activation only; they are replaced afterward. If Raspberry Pi Imager already configured SSH, leave **Create an additional SSH support account** unchecked to preserve the existing SSH user and keys. Otherwise check it and supply a new, distinct SSH support account. Confirm old bootstrap web credentials no longer work.
5. Reconfirm NTP synchronization (the wizard configures the server but cannot guarantee network reachability), then configure branding, content, playback and (if required) static network parameters.
6. After saving First-Time Setup, use the one-time **Restart Player** button to perform a controlled reboot. Reconnect via SSH and verify automatic kiosk launch on HDMI, as well as web administration from another workstation.

**Initial playlist:** A fresh appliance starts with one empty, active **Default** playlist. New assets are automatically added to that playlist as **disabled** items for review; enable them when ready. Existing playlist collections are not modified, and deliberately deleted default playlists are not recreated on subsequent startups.

## Acceptance checklist

- [ ] Pi boot/login correct; single labwc Chromium kiosk launches automatically, without a second kiosk service
- [ ] `pi-player-api.service`, `pi-player-health.timer`, and `pi-player-watchdog.timer` active
- [ ] `/api/health` returns `ok: true`, with zero missing/orphan/size-mismatched assets
- [ ] Database is new and empty before test uploads; unique `/etc/pi-player/environment` secret exists with `0600` permissions
- [ ] Permanent web admin credentials unique; temporary bootstrap web login rejected after setup; existing SSH credentials preserved when optional SSH creation is unchecked
- [ ] Local timezone and NTP synchronized; scheduled assets use local dates/times
- [ ] Image / PDF / video / website content upload, playback and removal checked
- [ ] **Always, Scheduled and Recurring** playlist settings save and reload; expiry disables only the relevant playlist item
- [ ] Playlist export/import preserves schedule settings (subject to acceptance tests on the audit branch)
- [ ] Controlled reboot returns to playback without manual assistance; dedicated Chromium profile singleton matches current hostname and active browser PID; no unexpected API, Chromium or GPU watchdog restart loop
- [ ] No site-specific credentials, IPs, operational assets or private keys copied from the original player

**Kiosk lifecycle:** a dedicated `pi-player`-only Chromium profile is used. On tty1 shutdown, the appliance stops that account's Chromium processes. On launch it cleans only the dedicated profile's stale Chromium Singleton symlinks when no Chromium remains under the appliance account. Never remove an active profile lock manually. The watchdog is restricted to the kiosk account and uses the same tty1 lifecycle hook.

## Diagnostics

```bash
hostnamectl
timedatectl
systemctl is-active pi-player-api.service getty@tty1.service
systemctl is-active pi-player-health.timer pi-player-watchdog.timer
curl --noproxy '*' -fsS http://127.0.0.1:8000/api/health
sudo journalctl -u pi-player-api.service -b --no-pager -n 50
```

## Security and release gate

Pi Player web administration currently uses HTTP on port 8000 and cookie-based login. Restrict it to a trusted management/staging network; do not directly publish it to the internet. Use approved HTTPS termination if network policy requires encrypted transport.

Before a fresh install, verify that the repository audit PR has been tested and merged to `main`. A clean install has **not** been proven merely because the existing office Pi is healthy.

## Hybrid video prerequisites and fresh-device acceptance

The default installer provisions Chromium, labwc and existing system prerequisites only. Optional MPV dependencies can be provisioned explicitly with the trusted checkout's `sudo bash deploy/video-dependencies.sh --mpv` (or `PI_PLAYER_MPV_DEPS=1` at install). Installing them does not activate MPV. The optional bundle includes MPV, FFmpeg and wlrctl. The supported opt-in must be separately provisioned.

Before releasing hybrid playback, validate a clean supported OS image using the documented bootstrap path, without manually installing missing packages or creating service accounts. Confirm the appliance account owns the live compositor session, its private runtime directory and Wayland socket, the user systemd manager is reachable, cgroup v2 is present, and the API and timers are healthy. Discover the UID and socket at runtime; never hard-code lab UID 1001 or loosen runtime permissions. Confirm actual video decoding and display handoff on hardware, not merely `mpv --hwdec=help`. Existing-device upgrades must provision any newly required OS dependencies before disruptive changes, preserve data and settings, and retain Chromium fallback. The shared video dependency provisioning step now runs before normal updater downtime and skips APT when all packages are installed. Rollback retains additive OS packages and restores the application/data snapshot. Clean-image and existing-device upgrade hardware acceptance remain outstanding.

### Development candidate: explicit MPV opt-in and artifact verification

MPV is OFF unless the supported root-managed opt-in is explicitly provisioned. The previous lab token is intentionally not migrated; never use it for production. See docs/pp06-activation.md and docs/pp07-upgrade-rollback.md. The API now reports a startup build fingerprint and updates verify target bytes and the loaded build ID. Legacy rollback still requires physical acceptance. These instructions describe the development candidate, not an approved production rollout.

PP20: Chromium-only updates do not require the optional package source. When supported MPV is explicitly opted in, prerequisites must be available before activation. Physical package installation remains a laboratory gate.

### Runtime ownership (PP22)

New installs and updates make the installed application tree (including the virtual environment and root-executed watchdog code) root-owned and remove group/other write permissions. The database, asset store and logs remain separate and owned by the existing appliance account. Normal updates stage the operator-trusted checkout in a root-private directory and verify its fingerprint before copying code and promoting host helpers; rollback promotes from the verified private snapshot before restarting the API. This assumes a trusted source checkout, existing known-good installation and root-only backup directory. It is not remediation of a compromised device or package supply chain. Use a clean trusted image instead if that assumption is uncertain.

PP26: Install and update use the same explicit `PI_PLAYER_MPV_DEPS=1` package request. Without that request, normal updates do not query optional MPV packages, even if a malformed or dangling opt-in file exists. Existing valid MPV installations retain their packages; missing binaries prevent specialist activation. Optional provisioning remains separate from activation. Legacy-token and manual rollback guards are unchanged.
