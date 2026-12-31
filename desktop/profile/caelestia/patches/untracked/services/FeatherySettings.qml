pragma Singleton

import QtQuick
import Quickshell
import Quickshell.Io

// FeatheryOne shell settings read from settings.json. Changes written by
// `feathery settings` are picked up live; missing or invalid files fall back to defaults.
Singleton {
    id: root

    property var data: ({})

    // Terminal icon shown in the bar for kitty: "padrao" (Material symbol) or "feathery" (branding logo).
    readonly property string terminalIcon: data?.appearance?.terminalIcon ?? "padrao"
    readonly property string branding: `${Quickshell.env("XDG_DATA_HOME") || `${Quickshell.env("HOME")}/.local/share`}/featheryone/branding`

    FileView {
        path: `${Quickshell.env("XDG_CONFIG_HOME") || `${Quickshell.env("HOME")}/.config`}/featheryone/settings.json`
        watchChanges: true
        printErrors: false
        onFileChanged: reload()
        onLoaded: {
            try {
                root.data = JSON.parse(text()) ?? {};
            } catch (e) {
                root.data = {};
            }
        }
        onLoadFailed: root.data = {}
    }
}
