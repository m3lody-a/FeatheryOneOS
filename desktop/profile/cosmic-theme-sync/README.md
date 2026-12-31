# COSMIC Theme Sync and Bridge

Integrates COSMIC Files and the COSMIC file chooser portal into a Hyprland +
Caelestia desktop session outside a full COSMIC desktop environment.

## Components

| Binary | Role |
|---|---|
| `cosmic-theme-sync` (`src/main.rs`) | Converts `~/.local/state/caelestia/scheme.json` into COSMIC Theme v2 (`com.system76.CosmicTheme.{Dark,Light}/v2`) plus legacy `CosmicTk` v1 keys using `libcosmic`'s `ThemeBuilder`. |
| `cosmic-bridge` (`src/bridge.rs`) | Provides minimal `com.system76.CosmicSettingsDaemon` config watching via inotify for live theme reloads and `org.freedesktop.FileManager1` ("Show in folder") support. |

## Build and Install

```bash
cargo build --release
install -m755 target/release/cosmic-theme-sync target/release/cosmic-bridge ~/.local/bin/
systemctl --user restart cosmic-bridge.service
cosmic-theme-sync
```

## Notes

- Keep `MemoryMax=infinity` on `cosmic-bridge.service` because applications
  launched via `org.freedesktop.FileManager1` inherit the service cgroup.
- When upgrading `cosmic-files`, check the `libcosmic` / `cosmic-theme` revision
  and update `rev` in `Cargo.toml` if the Theme schema changes.
