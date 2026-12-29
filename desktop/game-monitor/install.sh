#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
BIN="$HOME/.local/bin/hypr-game-monitor"
UNIT=hypr-game-monitor.service
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT_FILE="$UNIT_DIR/$UNIT"

main_model=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --main-model)
            main_model="${2:-}"
            shift 2
            ;;
        --uninstall)
            systemctl --user disable --now "$UNIT" 2>/dev/null || true
            rm -f -- "$BIN" "$BIN.troca" "$UNIT_FILE"
            systemctl --user daemon-reload 2>/dev/null || true
            echo "Removed hypr-game-monitor."
            exit 0
            ;;
        -h|--help)
            echo "usage: ./install.sh [--main-model <MONITOR_MODEL>] [--uninstall]"
            exit 0
            ;;
        *)
            echo "unknown argument: $1" >&2
            exit 2
            ;;
    esac
done

detect_main_model() {
    if command -v hyprctl >/dev/null 2>&1 && [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
        hyprctl monitors -j 2>/dev/null | python3 -c '
import json, sys
try:
    mons = [m for m in json.load(sys.stdin) if not m.get("disabled")]
    mons.sort(key=lambda m: float(m.get("refreshRate") or 0.0), reverse=True)
    if mons and mons[0].get("model"):
        print(mons[0]["model"])
except Exception:
    pass
'
    fi
}

cargo test --release
cargo build --release
mkdir -p "$(dirname "$BIN")" "$UNIT_DIR"
[[ -e $BIN ]] && cp -a -- "$BIN" "$BIN.troca"
install -m 0755 target/release/hypr-game-monitor "$BIN.novo"
mv -f -- "$BIN.novo" "$BIN"

if [[ ! -f $UNIT_FILE || -n $main_model ]]; then
    if [[ -z $main_model ]]; then
        main_model="$(detect_main_model || true)"
    fi
    if [[ -n $main_model ]]; then
        cat > "$UNIT_FILE" <<EOF
[Unit]
Description=FeatheryOne: route game windows and manage replay buffer
PartOf=graphical-session.target
After=graphical-session.target

[Service]
Type=simple
ExecStart=%h/.local/bin/hypr-game-monitor --main-model "${main_model}"
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
EOF
    fi
fi

if systemctl --user show-environment >/dev/null 2>&1 && [[ -f $UNIT_FILE ]]; then
    systemctl --user daemon-reload
    systemctl --user enable "$UNIT" >/dev/null 2>&1 || true
    if [[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ]]; then
        systemctl --user restart "$UNIT"
        sleep 1
        if systemctl --user is-active --quiet "$UNIT"; then
            rm -f -- "$BIN.troca"
            echo "Installed: $(stat -c %s "$BIN") bytes. Log: journalctl --user -u $UNIT"
        else
            [[ -e $BIN.troca ]] && mv -f -- "$BIN.troca" "$BIN" && systemctl --user restart "$UNIT"
            echo "the new version did not come up; the previous one was restored. Log: journalctl --user -u $UNIT" >&2
            exit 1
        fi
    else
        rm -f -- "$BIN.troca"
        echo "Installed binary and enabled $UNIT (will start with Hyprland)."
    fi
else
    rm -f -- "$BIN.troca"
    echo "Installed binary to $BIN. Pass --main-model <MODEL> inside Hyprland to generate $UNIT_FILE."
fi
