-- Generic game window rules. Games open on MON_MAIN (loaded from monitors.lua)
-- with full opacity and native fullscreen requests preserved.
local game_classes = '^(steam_app_[0-9]+|gamescope)$'

local main_rule = {
    name = 'games-monitor',
    match = { class = game_classes },
    sync_fullscreen = true,
    opacity = '1 override 1 override',
}
local content_rule = {
    name = 'games-content-monitor',
    match = { content = 'game' },
    sync_fullscreen = true,
    opacity = '1 override 1 override',
}

if MON_MAIN ~= nil and MON_MAIN ~= '' then
    main_rule.monitor = MON_MAIN
    content_rule.monitor = MON_MAIN
end

hl.window_rule(main_rule)
hl.window_rule(content_rule)
hl.window_rule({
    name = 'detected-game-settings',
    match = { tag = 'pc-game' },
    sync_fullscreen = true,
    opacity = '1 override 1 override',
})
