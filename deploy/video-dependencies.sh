#!/usr/bin/env bash
# Shared additive OS prerequisites for fresh installs and normal upgrades.
# No renderer activation, account migration, package removal or autoremove.
set -euo pipefail
[[ $(id -u) == 0 ]] || { echo 'Run video dependency provisioning as root' >&2; exit 1; }
mpv=0; lists_ready=0
for arg in "$@"; do
  case "$arg" in
    --mpv) mpv=1 ;;
    --lists-ready) lists_ready=1 ;;
    *) echo 'Usage: video-dependencies.sh [--mpv] [--lists-ready]' >&2; exit 2 ;;
  esac
done
if [[ $mpv == 0 ]]; then
  echo 'Chromium-only: optional MPV dependencies not requested.'
  exit 0
fi
missing=()
for package in mpv ffmpeg wlrctl; do
  status="$(dpkg-query -W -f='${Status}' "$package" 2>/dev/null || true)"
  [[ "$status" == 'install ok installed' ]] || missing+=("$package")
done
if (( ${#missing[@]} )); then
  export DEBIAN_FRONTEND=noninteractive
  [[ $lists_ready == 1 ]] || apt-get update
  apt-get install -y --no-upgrade --no-remove "${missing[@]}"
fi
for binary in mpv ffmpeg ffprobe wlrctl; do
  command -v "$binary" >/dev/null || { echo "Missing required binary: $binary" >&2; exit 1; }
done
echo 'Video dependencies available; renderer activation unchanged.'
