#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<EOF
usage: ./install.sh [--no-snapshots] [--uninstall]

Installs the FeatheryOne desktop tools for the current user.
For guided hardware, driver and desktop configuration, run ./feathery-setup instead.

Options:
  --no-snapshots   Skip root installation of featheryone-snapshot and the dnf hook
  --uninstall      Remove installed desktop tools, units and hooks

The game monitor and the Rust core have their own install.sh in
desktop/game-monitor and core.
EOF
}

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
D="$REPO/desktop"
BIN="$HOME/.local/bin"
SHARE="$HOME/.local/share/featheryone"
UNITS="$HOME/.config/systemd/user"
SYS_UNITS=/etc/systemd/system
ROOT_BIN=/usr/local/bin/featheryone-snapshot
DNF_HOOK=/etc/dnf/libdnf5-plugins/actions.d/featheryone-snapshot.actions
TOOLS=(feathery featheryone-nexus-install caelestia-scheme-from-waywallen wallpaper-sync featheryone-notify)
USER_UNITS=(featheryone-backup.service featheryone-backup.timer featheryone-nexus-install.service)
SNAP_UNITS=(featheryone-snapshot-status.service featheryone-snapshot-status.timer)

run_as_root() {
    if [[ $EUID -eq 0 ]]; then
        bash -e -c "$1" -- "${@:2}"
    elif sudo -n true 2>/dev/null || [[ -t 0 ]]; then
        sudo bash -e -c "$1" -- "${@:2}"
    elif command -v pkexec >/dev/null 2>&1; then
        pkexec bash -e -c "$1" -- "${@:2}"
    else
        sudo bash -e -c "$1" -- "${@:2}"
    fi
}

install_all() {
    local with_snapshots="$1"
    for cmd in python3 jq; do
        command -v "$cmd" >/dev/null || { echo "missing dependency: $cmd" >&2; exit 1; }
    done

    mkdir -p "$BIN" "$SHARE/nexus" "$SHARE/branding" "$UNITS/wallpaper-sync.service.d"
    for t in "${TOOLS[@]}"; do
        install -m 755 "$D/bin/$t" "$BIN/$t"
    done
    install -m 644 "$D/nexus/FeatheryColours.qml" "$D/nexus/nexus-registry.patch" "$SHARE/nexus/"
    install -m 644 "$D"/branding/* "$SHARE/branding/"
    for u in "${USER_UNITS[@]}"; do
        install -m 644 "$D/systemd/$u" "$UNITS/$u"
    done
    install -m 644 "$D/systemd/wallpaper-sync.service.d/featheryone.conf" "$UNITS/wallpaper-sync.service.d/"

    if [[ "$with_snapshots" == "1" ]]; then
        run_as_root '
            D="$1"; ROOT_BIN="$2"; DNF_HOOK="$3"; SYS_UNITS="$4"
            install -m 755 "$D/sbin/featheryone-snapshot" "$ROOT_BIN"
            install -D -m 644 "$D/dnf/featheryone-snapshot.actions" "$DNF_HOOK"
            install -m 644 "$D/systemd/system/featheryone-snapshot-status.service" "$SYS_UNITS/featheryone-snapshot-status.service"
            install -m 644 "$D/systemd/system/featheryone-snapshot-status.timer" "$SYS_UNITS/featheryone-snapshot-status.timer"
            systemctl daemon-reload
            systemctl enable --now featheryone-snapshot-status.timer >/dev/null 2>&1 || true
            "$ROOT_BIN" export-status >/dev/null 2>&1 || true
        ' "$D" "$ROOT_BIN" "$DNF_HOOK" "$SYS_UNITS"
    fi

    if systemctl --user show-environment >/dev/null 2>&1; then
        systemctl --user daemon-reload
        systemctl --user enable --now featheryone-backup.timer
        systemctl --user enable featheryone-nexus-install.service
    else
        echo "note: user systemd bus is not active in this session; units will activate on next graphical login."
    fi

    echo "Done. Set up ~/.config/featheryone/local.json before the first backup (see the wiki)."
}

uninstall_all() {
    if systemctl --user show-environment >/dev/null 2>&1; then
        systemctl --user disable --now featheryone-backup.timer featheryone-nexus-install.service 2>/dev/null || true
    fi
    for t in "${TOOLS[@]}"; do rm -f "$BIN/$t"; done
    for u in "${USER_UNITS[@]}"; do rm -f "$UNITS/$u"; done
    rm -f "$UNITS/wallpaper-sync.service.d/featheryone.conf"
    rmdir "$UNITS/wallpaper-sync.service.d" 2>/dev/null || true
    rm -rf "$SHARE/nexus" "$SHARE/branding"
    run_as_root '
        ROOT_BIN="$1"; DNF_HOOK="$2"; SYS_UNITS="$3"
        systemctl disable --now featheryone-snapshot-status.timer 2>/dev/null || true
        rm -f "$SYS_UNITS/featheryone-snapshot-status.service" "$SYS_UNITS/featheryone-snapshot-status.timer"
        rm -f "$ROOT_BIN" "$DNF_HOOK" /run/featheryone/snapshots.json
        systemctl daemon-reload 2>/dev/null || true
    ' "$ROOT_BIN" "$DNF_HOOK" "$SYS_UNITS"
    if systemctl --user show-environment >/dev/null 2>&1; then
        systemctl --user daemon-reload
    fi
    echo "Removed. Settings in ~/.config/featheryone were kept."
}

case "${1:-}" in
    "") install_all 1 ;;
    --no-snapshots) install_all 0 ;;
    --uninstall) uninstall_all ;;
    -h|--help) usage ;;
    *) usage >&2; exit 2 ;;
esac
