#!/usr/bin/env bash
# Code update with a verified local snapshot; never rerun appliance provisioning.
set -Eeuo pipefail
[[ $(id -u) == 0 ]] || { echo 'Run with sudo -E bash deploy/update.sh' >&2; exit 1; }
APP_DIR="${PI_PLAYER_APP_DIR:-/opt/pi-player-rk}"
DATA_DIR="${PI_PLAYER_DATA_DIR:-/var/lib/pi-player}"
BACKUP_ROOT="${PI_PLAYER_BACKUP_ROOT:-/var/backups/pi-player}"
SOURCE_DIR="$(cd "$(dirname "$0")/.." && pwd)"
# Never let a rollback silently revive the retired URL-token launcher.
# Activation changes are an explicit maintenance action, not an updater side effect.
if [[ -e /etc/pi-player/mpv-lab-token || -L /etc/pi-player/mpv-lab-token ]]; then
  echo 'Legacy MPV lab opt-in must be safely retired before update or rollback.' >&2
  exit 1
fi
if [[ ${1:-} == --rollback && ( -e /etc/pi-player/mpv-token || -L /etc/pi-player/mpv-token ) ]]; then
  echo 'Disable supported MPV opt-in before manual rollback.' >&2
  exit 1
fi
WATCHDOG_WAS_ACTIVE=0; HEALTH_WAS_ACTIVE=0; KIOSK_WAS_ACTIVE=0
systemctl is-active --quiet getty@tty1.service && KIOSK_WAS_ACTIVE=1 || true
systemctl is-active --quiet pi-player-watchdog.timer && WATCHDOG_WAS_ACTIVE=1 || true
systemctl is-active --quiet pi-player-health.timer && HEALTH_WAS_ACTIVE=1 || true
[[ -x "$APP_DIR/.venv/bin/python" && -d "$DATA_DIR" ]] || { echo 'Installed runtime or data directory not found' >&2; exit 1; }
# Root-private maintenance inputs and snapshots; never promote helper bytes
# from the live application after its service starts.
[[ ! -L "$APP_DIR" && ! -L "$BACKUP_ROOT" ]] || { echo 'Unsafe runtime or backup path' >&2; exit 1; }
[[ "$(realpath "$DATA_DIR")" != "$(realpath "$APP_DIR")" && "$(realpath "$DATA_DIR")" != "$(realpath "$APP_DIR")/"* ]] || { echo 'Data must be separate from installed code' >&2; exit 1; }
install -d -m 0700 -o root -g root "$BACKUP_ROOT"
work="$(mktemp -d "$BACKUP_ROOT/.update-XXXXXX")"
backup=""; changed=0; stopped=0
resume_timers() {
  if [[ $WATCHDOG_WAS_ACTIVE == 1 ]]; then systemctl start pi-player-watchdog.timer || return 1; fi
  if [[ $HEALTH_WAS_ACTIVE == 1 ]]; then systemctl start pi-player-health.timer || return 1; fi
}
stop_runtime() {
  stopped=1
  systemctl stop pi-player-watchdog.timer pi-player-health.timer || return 1
  systemctl stop pi-player-watchdog.service pi-player-health.service || return 1
  systemctl stop pi-player-api.service || return 1
}
artifact_id() {
  python3 "$SOURCE_DIR/pi_player/build_identity.py" "$1"
}
snapshot_id() {
  local snapshot="$1" actual
  [[ -f "$snapshot/complete" && -d "$snapshot/application/.venv" && -d "$snapshot/data" ]] || { echo 'Snapshot is incomplete' >&2; return 1; }
  actual="$(artifact_id "$snapshot/application")" || return 1
  if [[ -f "$snapshot/artifact-id" && "$(cat "$snapshot/artifact-id")" != "$actual" ]]; then
    echo 'Snapshot application fingerprint mismatch' >&2
    return 1
  fi
  printf '%s\n' "$actual"
}
verify_installed() {
  local actual
  actual="$(artifact_id "$APP_DIR")" || return 1
  [[ "$actual" == "$1" ]] || { echo 'Installed application fingerprint mismatch' >&2; return 1; }
}
seal_runtime() {
  chown -hR root:root "$APP_DIR" || return 1
  chmod -R go-w "$APP_DIR" || return 1
  local unsafe
  unsafe="$(find -P "$APP_DIR" ! -type l \( ! -uid 0 -o -perm /022 \) -print -quit)" || return 1
  [[ -z "$unsafe" ]] || { echo 'Installed runtime is not root controlled' >&2; return 1; }
}
restore_snapshot() {
  local snapshot="$1" expected
  expected="$(snapshot_id "$snapshot")" || return 1
  rsync -ac --delete "$snapshot/application/" "$APP_DIR/" || return 1
  rsync -ac --delete "$snapshot/data/" "$DATA_DIR/" || return 1
  seal_runtime || return 1
  verify_installed "$expected"
}
clear_application_bytecode() {
  # Do not follow symlinks. Remove both directory caches and legacy .pyc files.
  find -P "$APP_DIR/pi_player" -name __pycache__ -prune -exec rm -rf -- {} + || return 1
  find -P "$APP_DIR/pi_player" \( -name '*.pyc' -o -name '*.pyo' \) ! -type d -delete || return 1
}
start_api() {
  clear_application_bytecode || return 1
  systemctl start pi-player-api.service
}
runtime_version() {
  "$APP_DIR/.venv/bin/python" -c 'import sys;sys.path.insert(0,sys.argv[1]);from pi_player import __version__;print(__version__)' "$APP_DIR"
}
health_check() {
  local expected="$1" build="$2" response
  for attempt in $(seq 1 45); do
    if response="$(curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8000/api/health)"; then
      if printf '%s' "$response" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(not(d.get("ok") and d.get("version")==sys.argv[1] and (not sys.argv[2] or d.get("build_id")==sys.argv[2])))' "$expected" "$build"; then return 0; fi
    fi
    sleep 1
  done
  return 1
}
verify_running() {
  local expected build="" target="$1"
  verify_installed "$target" || return 1
  expected="$(runtime_version)" || return 1
  if [[ -f "$APP_DIR/pi_player/build_identity.py" ]]; then
    build="$target"
  else
    echo 'Legacy snapshot: file fingerprint readback verified; health has no loaded build ID.' >&2
  fi
  health_check "$expected" "$build"
}
sync_host_helpers() {
  local trusted_deploy="$1"
  if [[ -f /etc/systemd/system/getty@tty1.service.d/autologin.conf ]]; then
    # The caller supplies only the verified root-private stage or snapshot.
    for helper in pi-player-system kiosk-session-cleanup.sh; do
      [[ -f "$trusted_deploy/$helper" && ! -L "$trusted_deploy/$helper" ]] || return 1
    done
    install -o root -g root -m 0755 "$trusted_deploy/pi-player-system" /usr/local/sbin/pi-player-system || return 1
    install -o root -g root -m 0755 "$trusted_deploy/kiosk-session-cleanup.sh" /usr/local/sbin/pi-player-kiosk-cleanup || return 1
    if ! grep -Fq 'ExecStopPost=/usr/local/sbin/pi-player-kiosk-cleanup' /etc/systemd/system/getty@tty1.service.d/autologin.conf; then
      printf '\nExecStopPost=/usr/local/sbin/pi-player-kiosk-cleanup\n' >> /etc/systemd/system/getty@tty1.service.d/autologin.conf || return 1
    fi
    systemctl daemon-reload || return 1
  fi
}
recycle_kiosk() {
  if [[ $KIOSK_WAS_ACTIVE == 1 ]]; then
    systemctl restart getty@tty1.service || return 1
    systemctl is-active --quiet getty@tty1.service || return 1
    echo 'Expected kiosk unit active; physical output requires acceptance.'
  else
    echo 'No active tty1 kiosk session; no restart requested.'
  fi
}
finish_failure() {
  local result=$?
  trap - ERR
  set +e
  if [[ $changed == 1 ]]; then
    echo 'Update failed; restoring application and data snapshot.' >&2
    local prior_identity
    if stop_runtime && prior_identity="$(snapshot_id "$backup")" && restore_snapshot "$backup" &&
       sync_host_helpers "$backup/application/deploy" &&
       start_api && verify_running "$prior_identity"; then
      if recycle_kiosk && resume_timers; then
        echo 'Automatic rollback: restored runtime health verified; kiosk lifecycle command completed.' >&2
      else
        systemctl stop pi-player-watchdog.timer pi-player-health.timer
        echo "Restored API healthy but kiosk/timer recovery failed. Inspect kiosk; snapshot: $backup" >&2
        result=2
      fi
    else
      stop_runtime
      echo "Restore or restored-runtime verification failed. Inspect stopped services; snapshot: $backup" >&2
      result=2
    fi
  elif [[ $stopped == 1 ]]; then
    local original_identity
    if original_identity="$(artifact_id "$APP_DIR")" && seal_runtime && start_api &&
       verify_running "$original_identity"; then
      if recycle_kiosk && resume_timers; then
        echo 'Original runtime restarted and verified.' >&2
      else
        systemctl stop pi-player-watchdog.timer pi-player-health.timer
        echo 'Original API healthy but kiosk/timer recovery failed.' >&2
        result=2
      fi
    else
      stop_runtime
      echo 'Original runtime recovery failed; inspect stopped services.' >&2
      result=2
    fi
  fi
  rm -rf "$work"
  exit "$result"
}
trap finish_failure ERR
if [[ ${1:-} == --rollback ]]; then
  snapshot="$(realpath "${2:?Provide the snapshot directory}")"
  [[ "$snapshot" == "$BACKUP_ROOT/"* && -f "$snapshot/complete" ]] || { echo 'Use a completed snapshot under the backup directory' >&2; rm -rf "$work"; exit 1; }
  target_identity="$(snapshot_id "$snapshot")"
  trusted_deploy="$snapshot/application/deploy"
else
  [[ -z ${1:-} ]] || { echo 'Usage: update.sh [--rollback /var/backups/pi-player/snapshot]' >&2; exit 1; }
  # Match the installer's explicit package provisioning policy. A token
  # path (valid or invalid) is not a package installation request.
  # Rollback retains additive OS packages and never enables MPV.
  if [[ "${PI_PLAYER_MPV_DEPS:-0}" == 1 ]]; then
    bash "$SOURCE_DIR/deploy/video-dependencies.sh" --mpv
  else
    bash "$SOURCE_DIR/deploy/video-dependencies.sh"
  fi
  # Stage the trusted checkout once, verify its fingerprint, and use only
  # this root-private copy for runtime and privileged helper installation.
  target_identity="$(artifact_id "$SOURCE_DIR")"
  candidate="$work/candidate"
  mkdir -m 0700 "$candidate"
  for folder in pi_player static deploy; do
    mkdir "$candidate/$folder"
    rsync -ac --delete --exclude='__pycache__/' --exclude='*.pyc' --exclude='*.pyo' "$SOURCE_DIR/$folder/" "$candidate/$folder/"
  done
  cp "$SOURCE_DIR/requirements.txt" "$candidate/requirements.txt"
  [[ "$(artifact_id "$candidate")" == "$target_identity" ]] || { echo 'Candidate stage fingerprint mismatch' >&2; exit 1; }
  chown -hR root:root "$candidate"; chmod -R go-w "$candidate"
  trusted_deploy="$candidate/deploy"
  # Download before downtime. Inherited proxy/pip settings apply here.
  # The existing installed environment must be a trusted known-good baseline.
  "$APP_DIR/.venv/bin/python" -m pip download --disable-pip-version-check -r "$candidate/requirements.txt" -d "$work/wheels"
  "$APP_DIR/.venv/bin/python" -m compileall -q "$candidate/pi_player"
fi
stop_runtime
# Freeze writes to executable content before snapshot and mutation. This is
# a migration of a known-good installed baseline, not incident remediation.
seal_runtime
backup="$BACKUP_ROOT/$(date +%Y%m%d-%H%M%S)-$(basename "$work")"
mkdir -m 700 "$backup"
cp -a "$APP_DIR" "$backup/application"
cp -a "$DATA_DIR" "$backup/data"
artifact_id "$backup/application" > "$backup/artifact-id"
# Do not copy credential bytes. Record host opt-in state separately because it
# is deliberately outside the application/data snapshot.
if [[ -f /etc/pi-player/mpv-token && ! -L /etc/pi-player/mpv-token ]]; then
  stat -c 'supported opt-in: present owner=%U group=%G mode=%a' /etc/pi-player/mpv-token > "$backup/activation-state"
else
  printf 'supported opt-in: absent or unsafe\n' > "$backup/activation-state"
fi
touch "$backup/complete"
echo "Snapshot: $backup"
changed=1
if [[ ${1:-} == --rollback ]]; then
  restore_snapshot "$snapshot"
else
  for folder in pi_player static deploy; do
    rsync -ac --delete --exclude='__pycache__/' "$candidate/$folder/" "$APP_DIR/$folder/"
  done
  cp "$candidate/requirements.txt" "$APP_DIR/requirements.txt"
  seal_runtime
  "$APP_DIR/.venv/bin/python" -m pip install --disable-pip-version-check --no-index --find-links "$work/wheels" -r "$APP_DIR/requirements.txt"
  seal_runtime
fi
verify_installed "$target_identity"
clear_application_bytecode
expected="$(runtime_version)"
sync_host_helpers "$trusted_deploy"
start_api
verify_running "$target_identity"
# The graphical session is the sole kiosk owner; the old system-level kiosk
# unit remains unused. Do not resume watchdog timers until recovery is checked.
recycle_kiosk
resume_timers
echo "Verified application fingerprint: $target_identity"
changed=0
rm -rf "$work"
trap - ERR
echo "Update complete: $expected"
echo "Rollback: sudo -E bash $SOURCE_DIR/deploy/update.sh --rollback $backup"
