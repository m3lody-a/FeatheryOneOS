-- FeatheryOneOS Hyprland configuration (native Lua).

-- Optional hyprglass plugin support: when loaded by `glass apply`, transparent
-- windows use lower opacity so the glass shader shows through. Without the
-- plugin, standard opacity values apply.
local GLASS = hl.plugin ~= nil and hl.plugin.hyprglass ~= nil
local function glassy(simple, glass) return GLASS and glass or simple end

hl.config({
    ["input"] = {
        ["kb_layout"] = "us",
        ["kb_variant"] = "",
        ["follow_mouse"] = 1,
        ["sensitivity"] = 0,
        ["scroll_factor"] = 1.4,
        ["touchpad"] = {
            ["natural_scroll"] = true,
        },
    },
    ["general"] = {
        ["gaps_in"] = 5,
        ["gaps_out"] = 10,
        ["border_size"] = 2,
        ["col"] = {
            ["active_border"] = {
                colors = {
                    "rgba(cba6f7ee)",
                    "rgba(89b4faee)",
                },
                angle = 45,
            },
            ["inactive_border"] = "rgba(45475aaa)",
        },
        ["resize_on_border"] = true,
        ["layout"] = "dwindle",
    },
    ["decoration"] = {
        ["rounding"] = 12,
        ["active_opacity"] = 1.0,
        ["inactive_opacity"] = glassy(0.97, 0.92),
        ["fullscreen_opacity"] = 1.0,
        ["blur"] = {
            ["enabled"] = false,
        },
        ["shadow"] = {
            ["enabled"] = true,
            ["range"] = 14,
            ["render_power"] = 3,
            ["color"] = "rgba(00000055)",
        },
    },
    ["animations"] = {
        ["enabled"] = true,
    },
    ["dwindle"] = {
        ["preserve_split"] = true,
    },
    ["misc"] = {
        ["force_default_wallpaper"] = 0,
        ["disable_hyprland_logo"] = true,
        ["disable_hyprland_guiutils_check"] = true,
        ["disable_splash_rendering"] = true,
        ["allow_session_lock_restore"] = true,
    },
})

-- Optional installer override for keyboard layout and input settings.
pcall(dofile, os.getenv("HOME") .. "/.config/hypr/input.lua")

hl.config({ render = { direct_scanout = 1, cm_auto_hdr = 0 } })
hl.curve("easeOutQuint", { type = "bezier", points = { {0.23, 1}, {0.32, 1} } })
hl.animation({ leaf = "windows", enabled = true, speed = 4, bezier = "easeOutQuint", style = "popin 80%" })
hl.animation({ leaf = "fade", enabled = true, speed = 3, bezier = "easeOutQuint" })
hl.animation({ leaf = "workspaces", enabled = true, speed = 4, bezier = "easeOutQuint", style = "slide" })
hl.animation({ leaf = "border", enabled = true, speed = 5, bezier = "easeOutQuint" })

-- Monitors are assigned by role in monitors.lua (MON_MAIN = highest refresh rate
-- display, MON_TOP = secondary display). Global variables are shared with gaming.lua.
-- SDR is the default; Numpad 2 (`hdr-toggle`) toggles HDR via featheryone-hdr.lua.
local MON_TOP_POS = "auto-center-right"
MON_MAIN, MON_TOP, MON_MAIN_MODE, MON_TOP_MODE = "", "", "", ""
MON_MAIN_SCALE = 1
MON_MAIN_BITDEPTH, MON_MAIN_CM = 8, "srgb"
MON_MAIN_SDR_BRIGHTNESS, MON_MAIN_SDR_SATURATION = 1.0, 1.0
MON_MAIN_SDR_MAX_LUM, MON_MAIN_MAX_LUM = 80, -1
pcall(dofile, os.getenv("HOME") .. "/.config/hypr/monitors.lua")
pcall(dofile, (os.getenv("XDG_RUNTIME_DIR") or "/tmp") .. "/featheryone-hdr.lua")

if MON_MAIN ~= "" then
    hl.monitor({
        output = MON_MAIN,
        mode = MON_MAIN_MODE ~= "" and MON_MAIN_MODE or "highrr",
        position = "0x0",
        scale = MON_MAIN_SCALE or 1,
        vrr = 2,
        bitdepth = MON_MAIN_BITDEPTH,
        cm = MON_MAIN_CM,
        sdrbrightness = MON_MAIN_SDR_BRIGHTNESS,
        sdrsaturation = MON_MAIN_SDR_SATURATION,
        sdr_max_luminance = MON_MAIN_SDR_MAX_LUM,
        max_luminance = MON_MAIN_MAX_LUM,
    })
end
if MON_TOP ~= "" then
    hl.monitor({
        output = MON_TOP,
        mode = MON_TOP_MODE ~= "" and MON_TOP_MODE or "highrr",
        position = MON_TOP_POS,
        scale = 1,
        vrr = 2,
    })
end
hl.monitor({ output = "", mode = "preferred", position = "auto", scale = 1 })

-- Workspaces 1, 3, 4 on primary monitor; workspace 2 on secondary monitor.
if MON_MAIN ~= "" then
    hl.workspace_rule({ ["workspace"] = "1", ["monitor"] = MON_MAIN, ["default"] = true })
    hl.workspace_rule({ ["workspace"] = "3", ["monitor"] = MON_MAIN })
    hl.workspace_rule({ ["workspace"] = "4", ["monitor"] = MON_MAIN })
end
if MON_TOP ~= "" then
    hl.workspace_rule({ ["workspace"] = "2", ["monitor"] = MON_TOP, ["default"] = true })
end

-- Wayland, Qt, GTK, and Electron environment variables.
hl.env("XDG_CURRENT_DESKTOP", "Hyprland")
hl.env("XDG_SESSION_TYPE", "wayland")
hl.env("XDG_SESSION_DESKTOP", "Hyprland")
hl.env("QT_QPA_PLATFORM", "wayland;xcb")
hl.env("QT_QPA_PLATFORMTHEME", "kde")
hl.env("XCURSOR_THEME", "breeze_cursors")
hl.env("QT_WAYLAND_DISABLE_WINDOWDECORATION", "1")
hl.env("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
hl.env("GDK_BACKEND", "wayland,x11")
hl.env("MOZ_ENABLE_WAYLAND", "1")
hl.env("ELECTRON_OZONE_PLATFORM_HINT", "auto")
hl.env("NIXOS_OZONE_WL", "1")
hl.env("WLR_NO_HARDWARE_CURSORS", "0")
hl.env("XCURSOR_SIZE", "24")

-- Core application and window keybindings.
hl.bind("SUPER + E", hl.dsp.exec_cmd("sh -c 'command -v cosmic-files >/dev/null && exec cosmic-files || exec xdg-open \"$HOME\"'"))
hl.bind("SUPER + Return", hl.dsp.exec_cmd("kitty"))
hl.bind("CTRL + ALT + T", hl.dsp.exec_cmd("kitty"))
hl.bind("SUPER + Q", hl.dsp.window.close())
hl.bind("SUPER + SUPER_L", hl.dsp.exec_cmd("caelestia shell drawers toggle launcher"), { ["release"] = true })
hl.bind("SUPER + SHIFT + F", hl.dsp.window.float({ action = "toggle" }))
hl.bind("SUPER + P", hl.dsp.window.pseudo())
hl.bind("SUPER + J", hl.dsp.layout("togglesplit"))
hl.bind("SUPER + Z", function()
    local layout = hl.get_config("general:layout")
    hl.config({ general = { layout = layout == "master" and "dwindle" or "master" } })
end)
hl.bind("SUPER + SHIFT + Q", hl.dsp.exit())
hl.bind("SUPER + F", hl.dsp.window.fullscreen({ mode = "fullscreen" }))

hl.bind("SUPER + left", hl.dsp.focus({ direction = "left" }))
hl.bind("SUPER + right", hl.dsp.focus({ direction = "right" }))
hl.bind("SUPER + up", hl.dsp.focus({ direction = "up" }))
hl.bind("SUPER + down", hl.dsp.focus({ direction = "down" }))
hl.bind("SUPER + SHIFT + left", hl.dsp.window.move({ direction = "left" }))
hl.bind("SUPER + SHIFT + right", hl.dsp.window.move({ direction = "right" }))
hl.bind("SUPER + SHIFT + up", hl.dsp.window.move({ direction = "up" }))
hl.bind("SUPER + SHIFT + down", hl.dsp.window.move({ direction = "down" }))

hl.bind("SUPER + 1", hl.dsp.focus({ workspace = "1" }))
hl.bind("SUPER + 2", hl.dsp.focus({ workspace = "2" }))
hl.bind("SUPER + 3", hl.dsp.focus({ workspace = "3" }))
hl.bind("SUPER + 4", hl.dsp.focus({ workspace = "4" }))
hl.bind("SUPER + SHIFT + 1", hl.dsp.window.move({ workspace = "1" }))
hl.bind("SUPER + SHIFT + 2", hl.dsp.window.move({ workspace = "2" }))
hl.bind("SUPER + SHIFT + 3", hl.dsp.window.move({ workspace = "3" }))
hl.bind("SUPER + SHIFT + 4", hl.dsp.window.move({ workspace = "4" }))

if MON_TOP ~= "" then
    hl.bind("SUPER + ALT + up", hl.dsp.window.move({ monitor = MON_TOP }))
    hl.bind("SUPER + ALT + right", hl.dsp.window.move({ monitor = MON_TOP }))
end
if MON_MAIN ~= "" then
    hl.bind("SUPER + ALT + down", hl.dsp.window.move({ monitor = MON_MAIN }))
    hl.bind("SUPER + ALT + left", hl.dsp.window.move({ monitor = MON_MAIN }))
end
hl.bind("SUPER + ALT + Tab", hl.dsp.focus({ monitor = "+1" }))

hl.bind("SUPER + mouse_down", hl.dsp.focus({ workspace = "e+1" }))
hl.bind("SUPER + mouse_up", hl.dsp.focus({ workspace = "e-1" }))
hl.bind("SUPER + mouse:272", hl.dsp.window.drag(), { ["mouse"] = true })
hl.bind("SUPER + mouse:273", hl.dsp.window.resize(), { ["mouse"] = true })

hl.bind("SUPER + L", hl.dsp.exec_cmd("caelestia shell lock lock"))
hl.bind("SUPER + D", hl.dsp.exec_cmd("caelestia shell drawers toggle dashboard"))
hl.bind("SUPER + X", hl.dsp.exec_cmd("caelestia shell drawers toggle session"))
hl.bind("SUPER + SHIFT + W", hl.dsp.exec_cmd("wallpaper-sync"))
hl.bind("SUPER + V", hl.dsp.exec_cmd("caelestia clipboard"))
hl.bind("SUPER + A", hl.dsp.exec_cmd("sh -c 'command -v pavucontrol-qt >/dev/null && exec pavucontrol-qt || exec pavucontrol'"))
hl.bind("SUPER + B", hl.dsp.exec_cmd("hypr-peek-desktop on"))
hl.bind("SUPER + B", hl.dsp.exec_cmd("hypr-peek-desktop off"), { ["release"] = true })
hl.bind("SUPER + PERIOD", hl.dsp.exec_cmd("caelestia emoji -p"))

-- Audio, media, and brightness keys.
hl.bind("XF86AudioRaiseVolume", hl.dsp.exec_cmd("wpctl set-volume -l 1 @DEFAULT_AUDIO_SINK@ 5%+"), { ["repeating"] = true, ["locked"] = true })
hl.bind("XF86AudioLowerVolume", hl.dsp.exec_cmd("wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-"), { ["repeating"] = true, ["locked"] = true })
hl.bind("XF86AudioMute", hl.dsp.exec_cmd("wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle"), { ["locked"] = true })
hl.bind("XF86AudioPlay", hl.dsp.exec_cmd("playerctl play-pause"), { ["locked"] = true })
hl.bind("XF86AudioNext", hl.dsp.exec_cmd("playerctl next"), { ["locked"] = true })
hl.bind("XF86AudioPrev", hl.dsp.exec_cmd("playerctl previous"), { ["locked"] = true })
hl.bind("XF86MonBrightnessUp", hl.dsp.exec_cmd("brightnessctl s 5%+"), { ["repeating"] = true, ["locked"] = true })
hl.bind("XF86MonBrightnessDown", hl.dsp.exec_cmd("brightnessctl s 5%-"), { ["repeating"] = true, ["locked"] = true })

-- Screenshot and area picker bindings.
hl.bind("CTRL + Print", hl.dsp.exec_cmd("caelestia shell picker openFreezeClip"))
hl.bind("Print", hl.dsp.exec_cmd("caelestia shell picker openClip"))
hl.bind("SHIFT + Print", hl.dsp.exec_cmd("caelestia screenshot"))
hl.bind("SUPER + SHIFT + S", hl.dsp.exec_cmd("caelestia shell picker openFreeze"))

-- Numpad shortcuts: HDR toggle (Numpad 2), Game Mode (Numpad .), workspace cycle (Numpad 0).
hl.bind("code:88", hl.dsp.exec_cmd("~/.local/bin/hdr-toggle"), { ["ignore_mods"] = true })
hl.bind("code:91", hl.dsp.exec_cmd("qs -c caelestia ipc call gameMode toggle"), { ["ignore_mods"] = true })
hl.bind("code:90", hl.dsp.exec_cmd("~/.local/bin/workspace-cycle"), { ["ignore_mods"] = true })

-- Empty workspaces reserved for desktop peek.
if MON_MAIN ~= "" then
    hl.workspace_rule({ ["workspace"] = "91", ["monitor"] = MON_MAIN, ["default"] = false })
end
if MON_TOP ~= "" then
    hl.workspace_rule({ ["workspace"] = "92", ["monitor"] = MON_TOP, ["default"] = false })
end

-- Window rules.
hl.window_rule({ ["name"] = "share-picker", ["match"] = { ["class"] = "^(hyprland-share-picker)$" }, ["float"] = true })
hl.window_rule({ ["name"] = "polkit-agent", ["match"] = { ["class"] = "^(org.kde.polkit-kde-authentication-agent-1)$" }, ["float"] = true })
hl.window_rule({ ["name"] = "file-dialogs", ["match"] = { ["title"] = "^(Open File|Save File|Abrir arquivo|Salvar arquivo)$" }, ["float"] = true })
hl.window_rule({ ["name"] = "cosmic-files", ["match"] = { ["class"] = "^(com\\.system76\\.CosmicFiles)$" }, ["opacity"] = glassy(0.88, 0.70) })
hl.window_rule({ ["name"] = "cosmic-file-dialog", ["match"] = { ["class"] = "^(com\\.system76\\.CosmicFilesDialog)$" }, ["float"] = true, ["center"] = true, ["size"] = "1100 680", ["opacity"] = glassy(0.88, 0.70) })
hl.window_rule({ ["name"] = "spotify-webapp", ["match"] = { ["class"] = "^(chrome-open\\.spotify\\.com__-Default)$" }, ["opacity"] = glassy(0.90, 0.85) })
hl.window_rule({ ["name"] = "steam-theme-transparency", ["match"] = { ["class"] = "^(steam)$" }, ["opacity"] = glassy("0.97 override 0.97 override", "0.85 override 0.85 override") })
hl.window_rule({ ["name"] = "discord-client", ["match"] = { ["class"] = "^(equicord|Equicord|vesktop|Vesktop|vencord|Vencord)$" }, ["opacity"] = glassy("0.94 override 0.94 override", "0.84 override 0.84 override") })
hl.window_rule({ ["name"] = "steam-profile-opaque", ["match"] = { ["class"] = "^(steam)$", ["tag"] = "steam-opaque" }, ["opacity"] = "1 override 1 override" })
hl.window_rule({ ["name"] = "helium-video-opaque", ["match"] = { ["class"] = "^(helium)$", ["title"] = ".* - (YouTube|Twitch) - Helium$" }, ["opacity"] = "1 override 1 override" })

require("gaming")

-- Optional liquid glass configuration generated by `glass apply`.
pcall(dofile, (os.getenv("XDG_STATE_HOME") or (os.getenv("HOME") .. "/.local/state")) .. "/featheryone/glass.lua")

hl.on("hyprland.start", function()
    hl.exec_cmd("sh -c 'command -v xrandr >/dev/null && mon=$(hypr-monitor main 2>/dev/null) && [ -n \"$mon\" ] && xrandr --output \"$mon\" --primary'")
    hl.exec_cmd("sh -c 'dbus-update-activation-environment --systemd PATH WAYLAND_DISPLAY XDG_CURRENT_DESKTOP XDG_SESSION_TYPE XDG_SESSION_ID HYPRLAND_INSTANCE_SIGNATURE FEATHERYONE_SESSION && systemctl --user start hyprland-session.target'")
    hl.exec_cmd("sh -c '[ -x \"$HOME/.local/bin/glass\" ] && \"$HOME/.local/bin/glass\" apply'")
    hl.exec_cmd("~/.local/bin/feathery-polkit-agent")
    hl.exec_cmd("sleep 1 && caelestia shell -d")
    hl.exec_cmd("~/.local/bin/waywallen-start")
    hl.exec_cmd("sh -c '[ -x \"$HOME/.local/bin/feathery-autostart\" ] && \"$HOME/.local/bin/feathery-autostart\"'")
    hl.exec_cmd("sh -c 'command -v wl-paste >/dev/null && command -v cliphist >/dev/null && exec wl-paste --type text --watch cliphist store'")
    hl.exec_cmd("sh -c 'command -v wl-paste >/dev/null && command -v cliphist >/dev/null && exec wl-paste --type image --watch cliphist store'")
    hl.exec_cmd("hypridle")
end)

-- Generated from the active Caelestia palette.
pcall(dofile, os.getenv("HOME") .. "/.config/hypr/colours.lua")

-- Hardware cursors avoid invisible cursor issues during fullscreen direct scanout.
hl.config({ cursor = { no_hardware_cursors = 0 } })
