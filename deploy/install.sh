#!/usr/bin/env bash
#
# Installs Radar IA for the current user: systemd units, the Electron desktop app,
# its launcher and icon. Safe to re-run. sudo is needed only once, for the AppArmor
# profile, and the script prints that command instead of running it.

set -euo pipefail

readonly REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly EXPECTED_DIR="$HOME/.openclaw/news-watch"
readonly APP_DIR="$HOME/.local/opt/radar-ia"
readonly BIN_LINK="$HOME/.local/bin/radar-ia"
readonly UNIT_DIR="$HOME/.config/systemd/user"
readonly DESKTOP_FILE="$HOME/.local/share/applications/radar-ia.desktop"
readonly ICON_DIR="$HOME/.local/share/icons/hicolor"
readonly APPARMOR_SOURCE="$REPO_DIR/deploy/apparmor/radar-ia"
readonly APPARMOR_TARGET="/etc/apparmor.d/radar-ia"
readonly WM_CLASS="radar-ia"

log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }

check_location() {
  if [[ "$REPO_DIR" != "$EXPECTED_DIR" ]]; then
    warn "the systemd units and OpenClaw jobs expect the repo at $EXPECTED_DIR (found $REPO_DIR)"
  fi
}

load_node() {
  if ! command -v npm >/dev/null 2>&1 && [[ -s "$HOME/.nvm/nvm.sh" ]]; then
    export NVM_DIR="$HOME/.nvm"
    # shellcheck source=/dev/null
    source "$NVM_DIR/nvm.sh"
    nvm use 24 >/dev/null
  fi
  command -v npm >/dev/null 2>&1 || die "npm not found: install Node.js 24 first"
}

# The OpenClaw jobs call these two scripts at the root of the repo.
link_openclaw_scripts() {
  log "linking the scripts called by the OpenClaw jobs"
  local script
  for script in ai_news_watch.py ai_news_digest.py; do
    ln -sfn "server/src/$script" "$REPO_DIR/$script"
  done
}

install_units() {
  log "installing systemd user units"
  install -Dm644 -t "$UNIT_DIR" "$REPO_DIR"/deploy/systemd/*
  systemctl --user daemon-reload
  systemctl --user enable --now radar-ia.service openclaw-whatsapp-watchdog.timer
  systemctl --user restart radar-ia.service   # "enable --now" keeps a running server on the old code
}

build_app() {
  log "building the desktop app"
  (cd "$REPO_DIR/electron" && npm ci --no-audit --no-fund && npm run dist)
}

install_app() {
  log "installing the app into $APP_DIR"
  local build="$REPO_DIR/electron/dist/linux-unpacked"
  [[ -x "$build/radar-ia" ]] || die "build output not found at $build"
  mkdir -p "$(dirname "$APP_DIR")"
  rm -rf "$APP_DIR.new"
  cp -a "$build" "$APP_DIR.new"
  rm -rf "$APP_DIR"
  mv "$APP_DIR.new" "$APP_DIR"
  mkdir -p "$(dirname "$BIN_LINK")"
  ln -sfn "$APP_DIR/radar-ia" "$BIN_LINK"
}

install_launcher() {
  log "installing the menu entry and icon"
  install -Dm644 "$REPO_DIR/electron/assets/radar-ia.svg" "$ICON_DIR/scalable/apps/radar-ia.svg"
  install -Dm644 "$REPO_DIR/electron/assets/radar-ia.png" "$ICON_DIR/512x512/apps/radar-ia.png"
  mkdir -p "$(dirname "$DESKTOP_FILE")"
  sed -e "s|@BIN@|$APP_DIR/radar-ia|" -e "s|@WMCLASS@|$WM_CLASS|" \
    "$REPO_DIR/deploy/radar-ia.desktop.in" >"$DESKTOP_FILE"
  update-desktop-database "$(dirname "$DESKTOP_FILE")" 2>/dev/null || true
}

check_apparmor() {
  if [[ -f "$APPARMOR_TARGET" ]] && cmp -s "$APPARMOR_SOURCE" "$APPARMOR_TARGET"; then
    log "AppArmor profile already installed"
    return
  fi
  warn "one-time step: Ubuntu needs an AppArmor profile so the app can keep its sandbox on."
  warn "run these two commands, then open Radar IA from the menu:"
  printf '\n    sudo install -m644 %q %q\n    sudo apparmor_parser -r %q\n\n' \
    "$APPARMOR_SOURCE" "$APPARMOR_TARGET" "$APPARMOR_TARGET"
}

main() {
  check_location
  link_openclaw_scripts
  install_units
  load_node
  build_app
  install_app
  install_launcher
  check_apparmor
  log "done"
}

main "$@"
