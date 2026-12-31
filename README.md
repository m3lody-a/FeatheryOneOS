<p align="center">
  <img src="desktop/branding/featheryone-banner.png" alt="FeatheryOne">
</p>

# FeatheryOneOS

A Linux desktop built as one system with Hyprland 0.57.2, the Caelestia shell, Waywallen
wallpapers, and a unified Material You colour pipeline. Wallpaper colours propagate automatically
to Hyprland borders, the shell bar, Kitty, GTK and Qt apps, fastfetch, Helium, Equicord/Vesktop,
Spotify web, Steam, and COSMIC Files.

## Supported distributions

The guided installer supports three distribution families:

- **Fedora family**: Nobara 44 and Fedora 44+ (`dnf`). Includes optional Btrfs Timeshift snapshot
  hooks and automatic NVIDIA driver setup.
- **Arch family**: Arch Linux, CachyOS, EndeavourOS, and Manjaro (`pacman`). Requires `[multilib]`
  enabled for 32-bit gaming libraries.
- **Debian/Ubuntu family**: Debian Sid/Testing and Ubuntu 26.04+ (`apt`). Older releases do not
  meet the toolchain and library minimums for Hyprland 0.57.2 and are rejected cleanly during
  preflight with the exact minimum version needed.

On unsupported distributions, the graphical wizard still opens so you can inspect detected hardware,
but Apply is disabled.

## What the Desktop Visual profile sets up

When enabled (the default in the wizard), Step 3 builds and installs the full desktop profile:

- **Hyprland 0.57.2, Quickshell, Caelestia shell, and Waywallen v0.7.2** from pinned lock entries
  with local patches (FeatheryOne Colours Nexus page, lock screen primary card, top-screen
  dashboard, dual PipeWire audio tracker, and screen-share picker IPC).
- **Preconfigured Lua and shell configs**: `hyprland.lua`, `gaming.lua`, `hypridle.conf`,
  `xdph.conf`, `input.lua`, `monitors.lua`, Caelestia `shell.json` and `cli.json`, Waywallen
  `config.toml`, and Kitty with dynamic terminal colour sequences.
- **Automatic colour sync and helper scripts**: per-app theme sync units (optional apps are skipped
  safely when absent), desktop helpers (`hypr-monitor`, `hdr-toggle`, `workspace-cycle`,
  `feathery-share-picker`, `game-boost`, `sni-watcher`, `feathery-polkit-agent`), required fonts
  (`Material Symbols Rounded`, `Rubik`, `CaskaydiaCove Nerd Font`), and two bundled CC0 wallpapers.
- **Maintenance and gaming tools**: guided GPU driver and FSR/Gamescope setup, Btrfs snapshots and
  encrypted backups, the Hyprland game window monitor, optional liquid glass transparency, and an
  experimental Rust core (`featheryd`) that starts in shadow mode.

Existing configuration files are backed up automatically to
`~/.local/share/featheryone/backup-<timestamp>` before anything is overwritten.

## Quick start

Download the standalone `feathery-setup-linux-x86_64` executable from the
[latest release](https://github.com/m3lody-a/FeatheryOneOS/releases/latest) and run it. It opens a
GTK 4 wizard on graphical sessions or an interactive CLI wizard over TTY/SSH, with a live
EN / PT-BR toggle:

```bash
curl -fLO https://github.com/m3lody-a/FeatheryOneOS/releases/latest/download/feathery-setup-linux-x86_64
chmod +x feathery-setup-linux-x86_64
./feathery-setup-linux-x86_64
```

Simulate every planned command and file write without modifying the system:

```bash
./feathery-setup-linux-x86_64 --dry-run
```

Run a non-interactive full installation with detected defaults:

```bash
./feathery-setup-linux-x86_64 --cli --yes --profile full
```

Restore previously backed-up configs (defaults to the most recent backup if no timestamp is given):

```bash
./feathery-setup-linux-x86_64 --restore
./feathery-setup-linux-x86_64 --restore 20261230-143000
```

Or run directly from a local git clone:

```bash
git clone https://github.com/m3lody-a/FeatheryOneOS.git
cd FeatheryOneOS
./feathery-setup
```

The first-time source build of Hyprland 0.57.2, Quickshell, Caelestia, and Waywallen takes about
20 to 40 minutes depending on CPU cores and RAM. If interrupted, it resumes cleanly from already
installed components via `--skip-installed` (`python3 build/build.py build --all --install --skip-installed`).

If you only want to install the desktop scripts, units, and snapshot hook directly without the
wizard:

```bash
./install.sh
```

Full documentation for the desktop profile, installer steps, source builds, configuration, dual
boot, and recovery lives in the [wiki](https://github.com/m3lody-a/FeatheryOneOS/wiki).

## License

[PolyForm Strict 1.0.0](LICENSE.md) for project code. Third-party patches, fonts, and files keep
their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
