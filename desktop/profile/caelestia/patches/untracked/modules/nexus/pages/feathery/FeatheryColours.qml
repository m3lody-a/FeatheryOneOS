pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import Caelestia.Config
import qs.components
import qs.components.controls
import qs.services
import qs.utils
import qs.modules.nexus.common

// FeatheryOne Settings > Colours page.
// Reads ~/.config/featheryone/settings.json ("palette" and "appearance.glass").
// Live previews come from `feathery palette preview`, and applying invokes
// `feathery palette apply`, which regenerates scheme.json and syncs all apps.
PageBase {
    id: root

    readonly property string tool: `${Paths.home}/.local/bin/feathery`
    readonly property var defaults: ({
            mode: "dynamic",
            variant: "auto",
            lightDark: "auto",
            multicolor: true,
            customSeed: "#7c5cff"
        })
    readonly property var swatchKeys: ["primary", "secondary", "tertiary", "primaryContainer", "surfaceContainer", "surface", "onSurface", "error"]
    readonly property var presetSeeds: ["#7c5cff", "#3a7bd5", "#00a6a6", "#2ecc71", "#f4b400", "#ff7a3d", "#e5484d", "#d6409f"]

    property var saved: defaults
    property var pending: defaults
    property var previewColours: ({})
    property string previewInfo
    property string status
    // Transparency mode (appearance.glass) applies immediately without the Apply button.
    property string glass: "padrao"
    property string glassStatus
    readonly property bool dirty: JSON.stringify(pending) !== JSON.stringify(saved)
    readonly property bool multicolorApplies: pending.mode !== "custom" && (pending.variant === "auto" || pending.variant === "content")

    readonly property list<MenuItem> modeItems: [
        MenuItem {
            text: qsTr("Wallpaper (dinâmica)")
            icon: "wallpaper"
            value: "dynamic"
        },
        MenuItem {
            text: qsTr("Fixa")
            icon: "lock"
            value: "fixed"
        },
        MenuItem {
            text: qsTr("Cor própria")
            icon: "colorize"
            value: "custom"
        }
    ]
    readonly property list<MenuItem> variantItems: [
        MenuItem { text: qsTr("Automática"); icon: "auto_awesome"; value: "auto" },
        MenuItem { text: qsTr("Tonal"); icon: "palette"; value: "tonalspot" },
        MenuItem { text: qsTr("Vibrante"); icon: "palette"; value: "vibrant" },
        MenuItem { text: qsTr("Expressiva"); icon: "palette"; value: "expressive" },
        MenuItem { text: qsTr("Conteúdo"); icon: "palette"; value: "content" },
        MenuItem { text: qsTr("Fidelidade"); icon: "palette"; value: "fidelity" },
        MenuItem { text: qsTr("Salada de frutas"); icon: "palette"; value: "fruitsalad" },
        MenuItem { text: qsTr("Arco-íris"); icon: "palette"; value: "rainbow" },
        MenuItem { text: qsTr("Neutra"); icon: "palette"; value: "neutral" },
        MenuItem { text: qsTr("Monocromática"); icon: "palette"; value: "monochrome" }
    ]
    readonly property list<MenuItem> glassItems: [
        MenuItem { text: qsTr("Simples"); icon: "opacity"; value: "padrao" },
        MenuItem { text: qsTr("Vidro líquido"); icon: "water_drop"; value: "liquido" }
    ]
    readonly property list<MenuItem> lightDarkItems: [
        MenuItem { text: qsTr("Pelo wallpaper"); icon: "brightness_auto"; value: "auto" },
        MenuItem { text: qsTr("Claro"); icon: "light_mode"; value: "light" },
        MenuItem { text: qsTr("Escuro"); icon: "dark_mode"; value: "dark" }
    ]

    function load(text: string): void {
        let p = {};
        let g = "padrao";
        try {
            const all = JSON.parse(text);
            p = all.palette || {};
            g = all.appearance?.glass ?? "padrao";
        } catch (e) {
            p = {};
        }
        glass = g;
        const s = Object.assign({}, defaults, p);
        saved = s;
        pending = Object.assign({}, s);
        requestPreview();
    }

    function setPending(key: string, value: var): void {
        const p = Object.assign({}, pending);
        p[key] = value;
        pending = p;
        requestPreview();
    }

    function toolArgs(verb: string): list<string> {
        return [tool, "palette", verb, `mode=${pending.mode}`, `variant=${pending.variant}`, `lightDark=${pending.lightDark}`, `multicolor=${pending.multicolor}`, `customSeed=${pending.customSeed}`];
    }

    function requestPreview(): void {
        previewTimer.restart();
    }

    function hex(name: string): color {
        const v = previewColours[name];
        return v ? `#${v}` : "transparent";
    }

    title: qsTr("Cores")

    ColumnLayout {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        width: root.cappedWidth
        spacing: Tokens.spacing.extraSmall / 2

        // Non-visual helpers stay inside the single PageBase content item.
        FileView {
            path: `${Paths.home}/.config/featheryone/settings.json`
            watchChanges: true
            printErrors: false
            onFileChanged: reload()
            onLoaded: root.load(text())
            onLoadFailed: root.load("{}")
        }

        Timer {
            id: previewTimer

            interval: 250
            onTriggered: {
                previewProc.running = false;
                previewProc.command = root.toolArgs("preview");
                previewProc.running = true;
            }
        }

        Process {
            id: previewProc

            stdout: StdioCollector {
                onStreamFinished: {
                    try {
                        const d = JSON.parse(text);
                        root.previewColours = d.colours;
                        root.previewInfo = `${d.variant} · ${d.mode === "light" ? qsTr("claro") : qsTr("escuro")}`;
                    } catch (e) {
                        root.previewInfo = qsTr("prévia indisponível");
                    }
                }
            }
        }

        Process {
            id: glassProc

            onExited: code => root.glassStatus = code === 0 ? "" : qsTr("Não consegui trocar a transparência (rode `glass apply` no terminal para ver o motivo).")
        }

        Process {
            id: applyProc

            onExited: code => root.status = code === 0 ? qsTr("Aplicado. A paleta muda em alguns segundos em todo o sistema.") : qsTr("Não consegui aplicar (rode `feathery settings get` no terminal).")
        }

        SectionHeader {
            first: true
            text: qsTr("Prévia")
        }

        ConnectedRect {
            first: true
            last: true
            Layout.fillWidth: true
            implicitHeight: previewCol.implicitHeight + Tokens.padding.large * 2

            ColumnLayout {
                id: previewCol

                anchors.fill: parent
                anchors.margins: Tokens.padding.large
                anchors.leftMargin: Tokens.padding.largeIncreased
                anchors.rightMargin: Tokens.padding.largeIncreased
                spacing: Tokens.spacing.medium

                SwatchRow {
                    title: qsTr("Aplicada agora")
                    subtitle: Colours.light ? qsTr("claro") : qsTr("escuro")
                    swatches: [Colours.palette.m3primary, Colours.palette.m3secondary, Colours.palette.m3tertiary, Colours.palette.m3primaryContainer, Colours.palette.m3surfaceContainer, Colours.palette.m3surface, Colours.palette.m3onSurface, Colours.palette.m3error]
                }

                SwatchRow {
                    visible: root.dirty
                    title: qsTr("Com estas opções")
                    subtitle: previewProc.running ? qsTr("calculando…") : root.previewInfo
                    swatches: root.swatchKeys.map(k => root.hex(k))
                }
            }
        }

        SectionHeader {
            text: qsTr("Origem")
        }

        SelectRow {
            first: true
            last: root.pending.mode !== "custom"
            label: qsTr("De onde vêm as cores")
            subtext: ({
                    dynamic: qsTr("Seguem o wallpaper do Waywallen"),
                    fixed: qsTr("Trocar o wallpaper não muda mais as cores"),
                    custom: qsTr("Geradas a partir de uma cor sua")
                })[root.pending.mode] ?? ""
            menuItems: root.modeItems
            active: root.modeItems.find(i => i.value === root.pending.mode) ?? root.modeItems[0]
            onSelected: item => root.setPending("mode", item.value)
        }

        TextFieldRow {
            visible: root.pending.mode === "custom"
            label: qsTr("Cor de destaque")
            subtext: qsTr("Hexadecimal, por exemplo #3a7bd5")
            value: root.pending.customSeed
            smallField: true
            onEditingFinished: v => {
                const t = v.trim().toLowerCase();
                if (/^#?[0-9a-f]{6}$/.test(t))
                    root.setPending("customSeed", t.startsWith("#") ? t : `#${t}`);
            }
        }

        ConnectedRect {
            visible: root.pending.mode === "custom"
            last: true
            Layout.fillWidth: true
            implicitHeight: presetFlow.implicitHeight + Tokens.padding.medium * 2

            Flow {
                id: presetFlow

                anchors.fill: parent
                anchors.margins: Tokens.padding.medium
                anchors.leftMargin: Tokens.padding.largeIncreased
                spacing: Tokens.spacing.small

                Repeater {
                    model: root.presetSeeds

                    StyledRect {
                        id: preset

                        required property string modelData

                        implicitWidth: 34
                        implicitHeight: 34
                        radius: Tokens.rounding.full
                        color: modelData
                        border.width: root.pending.customSeed === modelData ? 3 : 0
                        border.color: Colours.palette.m3onSurface

                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.setPending("customSeed", preset.modelData)
                        }
                    }
                }
            }
        }

        SectionHeader {
            text: qsTr("Estilo")
        }

        SelectRow {
            first: true
            label: qsTr("Variante")
            subtext: root.pending.variant === "auto" ? qsTr("Conteúdo para wallpapers coloridos, neutra para os quase cinza") : qsTr("Variante fixa do Material You")
            menuItems: root.variantItems
            active: root.variantItems.find(i => i.value === root.pending.variant) ?? root.variantItems[0]
            onSelected: item => root.setPending("variant", item.value)
        }

        SelectRow {
            label: qsTr("Claro ou escuro")
            subtext: root.pending.lightDark === "auto" ? qsTr("Decidido pelo brilho do wallpaper") : qsTr("Sempre assim, qualquer que seja o wallpaper")
            menuItems: root.lightDarkItems
            active: root.lightDarkItems.find(i => i.value === root.pending.lightDark) ?? root.lightDarkItems[0]
            onSelected: item => root.setPending("lightDark", item.value)
        }

        ToggleRow {
            Layout.topMargin: Tokens.spacing.extraSmall / 2 - parent.spacing

            last: true
            enabled: root.multicolorApplies
            opacity: enabled ? 1 : 0.5
            text: qsTr("Multicor")
            subtext: root.multicolorApplies ? qsTr("Secundária e terciária vêm dos outros acentos do wallpaper") : qsTr("Só vale na variante automática/conteúdo, sem cor própria")
            checked: root.pending.multicolor
            onToggled: root.setPending("multicolor", checked)
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: Tokens.spacing.large
            spacing: Tokens.spacing.small

            StyledText {
                Layout.fillWidth: true
                text: root.status
                color: Colours.palette.m3outline
                font: Tokens.font.label.small
                wrapMode: Text.WordWrap
            }

            IconTextButton {
                icon: "restart_alt"
                text: qsTr("Padrão")
                type: IconTextButton.Text
                horizontalPadding: Tokens.padding.large
                verticalPadding: Tokens.padding.medium
                disabled: JSON.stringify(root.pending) === JSON.stringify(root.defaults)
                onClicked: {
                    root.pending = Object.assign({}, root.defaults);
                    root.requestPreview();
                }
            }

            IconTextButton {
                icon: "check"
                text: qsTr("Aplicar")
                isRound: true
                type: IconTextButton.Filled
                horizontalPadding: Tokens.padding.extraLarge
                verticalPadding: Tokens.padding.medium
                disabled: !root.dirty || applyProc.running
                onClicked: {
                    root.status = qsTr("Aplicando…");
                    applyProc.command = root.toolArgs("apply");
                    applyProc.running = true;
                }
            }
        }

        StyledText {
            Layout.fillWidth: true
            Layout.topMargin: Tokens.spacing.medium
            text: qsTr("O seletor de wallpaper e o interruptor \"Dark theme\" da página Wallpaper & style valem só até a próxima troca de wallpaper; as opções daqui ficam salvas e são aplicadas em todo o sistema.")
            color: Colours.palette.m3outline
            font: Tokens.font.label.small
            wrapMode: Text.WordWrap
        }

        SectionHeader {
            text: qsTr("Transparência")
        }

        SelectRow {
            first: true
            last: true
            label: qsTr("Janelas e painéis")
            subtext: root.glass === "liquido"
                ? qsTr("Vidro líquido atrás de tudo que é transparente, com o tom da paleta. Sai no modo jogo e em tela cheia.")
                : qsTr("Só a opacidade, sem desfoque: o mais leve para a GPU.")
            menuItems: root.glassItems
            active: root.glassItems.find(i => i.value === root.glass) ?? root.glassItems[0]
            onSelected: item => {
                if (item.value === root.glass || glassProc.running)
                    return;
                root.glass = item.value;
                root.glassStatus = qsTr("Trocando…");
                glassProc.command = [root.tool, "settings", "set", "appearance.glass", item.value];
                glassProc.running = true;
            }
        }

        StyledText {
            Layout.fillWidth: true
            visible: root.glassStatus !== ""
            text: root.glassStatus
            color: Colours.palette.m3outline
            font: Tokens.font.label.small
            wrapMode: Text.WordWrap
        }
    }

    component SwatchRow: ColumnLayout {
        id: swatchRow

        property string title
        property string subtitle
        property var swatches: []

        Layout.fillWidth: true
        spacing: Tokens.spacing.small

        RowLayout {
            Layout.fillWidth: true

            StyledText {
                text: swatchRow.title
                font: Tokens.font.body.small
            }

            StyledText {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignRight
                text: swatchRow.subtitle
                color: Colours.palette.m3outline
                font: Tokens.font.label.small
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: Tokens.spacing.small

            Repeater {
                model: swatchRow.swatches

                StyledRect {
                    required property color modelData

                    Layout.fillWidth: true
                    implicitHeight: 40
                    radius: Tokens.rounding.medium
                    color: modelData
                    border.width: 1
                    border.color: Qt.alpha(Colours.palette.m3outline, 0.35)
                }
            }
        }
    }
}
