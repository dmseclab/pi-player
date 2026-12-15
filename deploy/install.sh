#!/usr/bin/env bash
set -euo pipefail
APP_DIR="/opt/pi-player-rk"; DATA_DIR="/var/lib/pi-player"; LOG_DIR="/var/log/pi-player"; APPLIANCE="${PI_PLAYER_APPLIANCE:-0}"; APP_USER="${PI_PLAYER_USER:-pi}"; [[ "$APPLIANCE" == "1" ]] && APP_USER="pi-player"; FRESH_APPLIANCE=0; [[ "$APPLIANCE" == "1" && ! -f "$DATA_DIR/pi_player.sqlite3" ]] && FRESH_APPLIANCE=1
[[ "$(id -u)" -eq 0 ]] || { echo "Run this installer with sudo."; exit 1; }
if ! id "$APP_USER" >/dev/null 2>&1; then [[ "$APPLIANCE" == "1" ]] && useradd -m -s /bin/bash -G video,input,render "$APP_USER" || { echo "User '$APP_USER' does not exist." >&2; exit 1; }; fi
export DEBIAN_FRONTEND=noninteractive
apt-get update; apt-get install -y git ca-certificates curl python3 python3-venv python3-pip logrotate rsync chromium labwc seatd dbus-user-session xwayland openssh-server sudo network-manager
if [[ "${PI_PLAYER_MPV_DEPS:-0}" == 1 ]]; then
  bash "$(dirname "$0")/video-dependencies.sh" --mpv --lists-ready
else
  bash "$(dirname "$0")/video-dependencies.sh"
fi
systemctl enable --now ssh seatd
mkdir -p "$APP_DIR" "$DATA_DIR/assets" "$DATA_DIR/tmp" "$LOG_DIR" /etc/pi-player
rsync -a --delete --exclude ".git" --exclude ".venv" --exclude "data" --exclude "*.tar.gz" ./ "$APP_DIR"/
# Install only from the trusted operator-selected checkout. The runtime,
# including root-executed watchdog code, must not be appliance-writable.
chown -hR root:root "$APP_DIR"
chmod -R go-w "$APP_DIR"
python3 -m venv "$APP_DIR/.venv"; "$APP_DIR/.venv/bin/pip" install --upgrade pip; "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"
chown -R "$APP_USER:$APP_USER" "$DATA_DIR" "$LOG_DIR"
# The installed source may replace same-timestamp Python modules.
find -P "$APP_DIR/pi_player" -name __pycache__ -prune -exec rm -rf -- {} +
find -P "$APP_DIR/pi_player" \( -name '*.pyc' -o -name '*.pyo' \) ! -type d -delete
# The kiosk is owned exclusively by the tty1 -> labwc graphical session below.
# Do not install/enable pi-player-kiosk.service as a second Chromium owner.
for unit in pi-player-api.service pi-player-health.service; do sed "s/^User=pi$/User=$APP_USER/; s/^Group=pi$/Group=$APP_USER/; s#/home/pi/#/home/$APP_USER/#g" "$APP_DIR/deploy/$unit" > "/etc/systemd/system/$unit"; done
systemctl disable --now pi-player-kiosk.service >/dev/null 2>&1 || true
rm -f /etc/systemd/system/pi-player-kiosk.service
install -m 0644 "$APP_DIR/deploy/pi-player-health.timer" /etc/systemd/system/pi-player-health.timer; install -m 0644 "$APP_DIR/deploy/pi-player-watchdog.service" /etc/systemd/system/pi-player-watchdog.service; install -m 0644 "$APP_DIR/deploy/pi-player-watchdog.timer" /etc/systemd/system/pi-player-watchdog.timer; chmod 0755 "$APP_DIR/deploy/pi-player-watchdog.sh"
sed "s/create 0640 pi pi/create 0640 $APP_USER $APP_USER/" "$APP_DIR/deploy/pi-player.logrotate" > /etc/logrotate.d/pi-player
# Preserve bounded system journal diagnostics across appliance reboots.
if [[ "$APPLIANCE" == "1" ]]; then
  install -d -m 0755 /etc/systemd/journald.conf.d /var/log/journal
  printf '[Journal]\nStorage=persistent\nSystemMaxUse=100M\nSystemKeepFree=1G\n' > /etc/systemd/journald.conf.d/90-pi-player-persistent.conf
  chmod 0644 /etc/systemd/journald.conf.d/90-pi-player-persistent.conf
fi
install -o root -g root -m 0755 "$APP_DIR/deploy/kiosk-session-cleanup.sh" /usr/local/sbin/pi-player-kiosk-cleanup; install -o root -g root -m 0755 "$APP_DIR/deploy/pi-player-system" /usr/local/sbin/pi-player-system; printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/pi-player-system *\n' "$APP_USER" > /etc/sudoers.d/pi-player-system; chmod 0440 /etc/sudoers.d/pi-player-system
if [[ ! -f /etc/pi-player/environment ]]; then printf 'PI_PLAYER_SESSION_SECRET=%s\n' "$(python3 -c 'import secrets; print(secrets.token_hex(32))')" > /etc/pi-player/environment; chmod 0600 /etc/pi-player/environment; fi
USER_HOME="$(getent passwd "$APP_USER"|cut -d: -f6)"; LABWC_DIR="$USER_HOME/.config/labwc"; mkdir -p "$LABWC_DIR"; AUTOSTART="$LABWC_DIR/autostart"; touch "$AUTOSTART"; START_LINE="sleep 8 && $APP_DIR/deploy/launch-kiosk.sh &"; grep -Fq "$APP_DIR/deploy/launch-kiosk.sh" "$AUTOSTART" || printf '\n# Pi Player RK kiosk\n%s\n' "$START_LINE" >> "$AUTOSTART"; chown -R "$APP_USER:$APP_USER" "$USER_HOME/.config"
if [[ "$APPLIANCE" == "1" ]]; then mkdir -p /etc/systemd/system/getty@tty1.service.d; printf '[Service]\nExecStart=\nExecStart=-/sbin/agetty --autologin %s --noclear %%I $TERM\nExecStopPost=/usr/local/sbin/pi-player-kiosk-cleanup\n' "$APP_USER" > /etc/systemd/system/getty@tty1.service.d/autologin.conf; printf 'if [ -z "$WAYLAND_DISPLAY" ] && [ "${XDG_VTNR:-}" = "1" ]; then\n    exec dbus-run-session labwc\nfi\n' > "$USER_HOME/.bash_profile"; chown "$APP_USER:$APP_USER" "$USER_HOME/.bash_profile"; fi
if [[ "$FRESH_APPLIANCE" == "1" ]]; then cd "$APP_DIR"; PI_PLAYER_DATA_DIR="$DATA_DIR" "$APP_DIR/.venv/bin/python" - <<'PY'
from pi_player.db import init_db, db, set_setting
init_db()
with db() as c:
    set_setting(c, "setup_required", "1")
PY
chown -R "$APP_USER:$APP_USER" "$DATA_DIR"
fi
systemctl daemon-reload; systemctl enable pi-player-api.service; systemctl restart pi-player-api.service; systemctl enable --now pi-player-health.timer; [[ "$APPLIANCE" == "1" ]] && systemctl enable --now pi-player-watchdog.timer || true
# On an existing appliance, recycle the single graphical session after an update
# so Chromium loads the frontend that matches the newly installed backend.
if [[ "$APPLIANCE" == "1" && "$FRESH_APPLIANCE" == "0" ]]; then systemctl restart getty@tty1.service || true; fi
echo "Installed Pi Player RK."; [[ "$APPLIANCE" == "1" ]] && echo "Appliance mode enabled."; echo "API: http://<pi-address>:8000/"; echo "Health: http://127.0.0.1:8000/api/health"; echo "Reboot to test the full kiosk boot."
