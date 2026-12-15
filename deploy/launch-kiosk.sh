#!/usr/bin/env bash
set -euo pipefail

URL="${PI_PLAYER_URL:-http://127.0.0.1:8000/player}"
HEALTH_URL="${PI_PLAYER_HEALTH_URL:-http://127.0.0.1:8000/api/health}"

if command -v chromium >/dev/null 2>&1; then
  BROWSER="$(command -v chromium)"
elif command -v chromium-browser >/dev/null 2>&1; then
  BROWSER="$(command -v chromium-browser)"
else
  echo "Chromium is not installed" >&2
  exit 1
fi

# Wait for the local Pi Player API before opening Chromium. This avoids a
# transient 127.0.0.1 connection-refused page during boot on slower systems.
for _ in $(seq 1 60); do
  if curl --noproxy '*' -fsS "$HEALTH_URL" >/dev/null 2>&1; then
    break
  fi
  sleep 1
done

if ! curl --noproxy '*' -fsS "$HEALTH_URL" >/dev/null 2>&1; then
  echo "Pi Player API did not become healthy within 60 seconds" >&2
  exit 1
fi

# The appliance account owns one display browser. Never launch a second
# Chromium against a live profile (including an orphan from an old session).
if pgrep -u "$(id -u)" -x chromium >/dev/null 2>&1; then
  echo "Chromium already running for the kiosk user; declining duplicate launch" >&2
  exit 0
else
  [[ $? == 1 ]] || { echo 'Chromium inventory unavailable; refusing launch' >&2; exit 1; }
fi

# Use a profile owned exclusively by Pi Player, not the browser's default
# interactive profile. Reap stale Singleton symlinks only when no browser
# remains alive under the dedicated kiosk account.
PROFILE_DIR="${PI_PLAYER_CHROMIUM_PROFILE:-$HOME/.config/pi-player-kiosk-chromium}"
mkdir -p "$PROFILE_DIR"
for entry in SingletonLock SingletonSocket SingletonCookie; do
  if [[ -L "$PROFILE_DIR/$entry" ]]; then
    rm -- "$PROFILE_DIR/$entry"
  fi
done

# Explicit opt-in. The browser receives only a private file path, never a
# reusable credential in its arguments or navigation URL. The local API
# exchanges the file-origin form POST for an ephemeral HttpOnly session.
prepare_mpv_bootstrap() (
  umask 077
  local runtime="/run/user/$(id -u)" token_file="/etc/pi-player/mpv-token"
  local mode token tmp destination attempt="$1"
  [[ "$attempt" =~ ^[a-f0-9]{32}$ ]] || return 1
  [[ -d "$runtime" && ! -L "$runtime" && "$(stat -c '%u:%a' "$runtime")" == "$(id -u):700" ]] || return 1
  destination="$runtime/pi-player-mpv-bootstrap.html"
  rm -f -- "$destination" || return 1
  [[ -x /usr/bin/mpv && -x /usr/bin/wlrctl ]] || return 1
  [[ -f "$token_file" && ! -L "$token_file" && -r "$token_file" && "$(stat -c '%u' "$token_file")" == 0 ]] || return 1
  mode="$(stat -c '%a' "$token_file")" || return 1
  [[ "$mode" == 400 || "$mode" == 440 || "$mode" == 600 || "$mode" == 640 ]] || return 1
  token="$(cat "$token_file")" || return 1
  [[ "$token" =~ ^[a-f0-9]{64}$ ]] || return 1
  tmp="$(mktemp "$runtime/.pi-player-mpv-bootstrap.XXXXXX")" || return 1
  if ! printf '%s%s%s%s%s\n' '<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer"><form method="post" action="http://127.0.0.1:8000/api/player/mpv-bootstrap?attempt=' "$attempt" '"><input type="hidden" name="token" value="' "$token" '"><button type="submit">Start player</button></form><script>document.forms[0].submit()</script>' > "$tmp"; then
    rm -f -- "$tmp"; return 1
  fi
  unset token
  if ! mv -T -- "$tmp" "$destination"; then rm -f -- "$tmp"; return 1; fi
  printf 'file://%s\n' "$destination"
)
# Both launches use the same Chromium profile and arguments.
BROWSER_ARGS=(
  --user-data-dir="$PROFILE_DIR"
  --kiosk
  --noerrdialogs
  --disable-infobars
  --disable-session-crashed-bubble
  --disable-popup-blocking
  --disable-background-networking
  --disable-component-update
  --disable-sync
  --no-first-run
  --start-maximized
  --autoplay-policy=no-user-gesture-required
  --disable-accelerated-video-decode
  --ozone-platform=wayland
)
# Direct-display configurations use the existing ordinary navigation. The
# internal player is the only page that can acknowledge playlist startup.
player_is_local() {
  local status
  status="$(curl --noproxy '*' -sS --max-time 2 -o /dev/null -w '%{http_code}' "$URL")" || return 1
  [[ "$status" == 200 ]]
}
startup_acknowledged() {
  local reply
  reply="$(curl --noproxy '*' -fsS --max-time 1 http://127.0.0.1:8000/api/player/watchdog)" || return 1
  printf '%s' "$reply" | python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("startup_attempt") != sys.argv[1])' "$1" 2>/dev/null
}
if [[ "$URL" == "http://127.0.0.1:8000/player" ]] &&
   player_is_local &&
   attempt="$(python3 -c 'import uuid; print(uuid.uuid4().hex)')" &&
   bootstrap_url="$(prepare_mpv_bootstrap "$attempt")"; then
  bootstrap_file="${bootstrap_url#file://}"
  "$BROWSER" "${BROWSER_ARGS[@]}" "$bootstrap_url" &
  browser_pid=$!
  # A consumed form is credential cleanup, not navigation readiness.
  # Poll the existing telemetry for this specific non-secret attempt.
  trap 'rm -f -- "$bootstrap_file"; kill "$browser_pid" 2>/dev/null || true; exit 1' HUP INT TERM
  for _ in $(seq 1 15); do
    kill -0 "$browser_pid" 2>/dev/null || break
    if startup_acknowledged "$attempt" && kill -0 "$browser_pid" 2>/dev/null; then
      if rm -f -- "$bootstrap_file"; then
        trap - HUP INT TERM
        wait "$browser_pid"
        exit $?
      fi
      break
    fi
    sleep 1
  done
  rm -f -- "$bootstrap_file"
  kill -TERM "$browser_pid" 2>/dev/null || true
  for _ in $(seq 1 5); do
    kill -0 "$browser_pid" 2>/dev/null || break
    sleep 1
  done
  if kill -0 "$browser_pid" 2>/dev/null; then
    kill -KILL "$browser_pid" 2>/dev/null || true
    for _ in $(seq 1 5); do
      kill -0 "$browser_pid" 2>/dev/null || break
      sleep 1
    done
  fi
  trap - HUP INT TERM
  if kill -0 "$browser_pid" 2>/dev/null; then
    echo 'Bootstrap browser retirement unverified; kiosk recovery required' >&2
    exit 1
  fi
  wait "$browser_pid" 2>/dev/null || true
  # Never open a competing browser if cleanup is uncertain.
  if pgrep -u "$(id -u)" -x chromium >/dev/null 2>&1; then
    echo 'Bootstrap browser cleanup unverified; kiosk recovery required' >&2
    exit 1
  else
    [[ $? == 1 ]] || { echo 'Chromium inventory unavailable; refusing fallback' >&2; exit 1; }
  fi
  echo 'MPV bootstrap not acknowledged; starting Chromium-only signage' >&2
  # A late response could have installed an MPV cookie. Suppress new MPV
  # starts on the fallback page, but retain verified renderer cleanup.
  URL="$URL?mpv=off"
fi
exec "$BROWSER" "${BROWSER_ARGS[@]}" "$URL"
