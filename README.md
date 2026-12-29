<p align="center">
  <img src="desktop/branding/featheryone-banner.png" alt="FeatheryOne">
</p>

# FeatheryOneOS

A Linux desktop built as one system on Nobara 44 (or Fedora) with Hyprland, the Caelestia shell and
Waywallen wallpapers. Wallpaper colours propagate automatically to the bar, terminal, GTK/Qt apps,
Steam and Discord.

This repository contains the tools that run and maintain the desktop:

- Btrfs snapshots before package changes, configuration mirroring and encrypted backups
- A guided installer (`./feathery-setup`) for GPU drivers, gaming tools and desktop preferences
- A reproducible source build of Hyprland, Quickshell and companion packages
- A colour settings page inside Caelestia Nexus, with optional liquid glass transparency
- A Hyprland game window router and an experimental Rust core (`featheryd`) that starts in shadow mode

## Quick start

Clone the repository and launch the setup wizard (GTK 4 on graphical sessions, interactive CLI over
TTY or SSH, with a real-time EN / PT-BR toggle and dry-run simulation):

```bash
git clone https://github.com/m3lody-a/FeatheryOneOS.git
cd FeatheryOneOS
./feathery-setup
```

To test the planned commands without modifying the machine:

```bash
./feathery-setup --dry-run
```

If you only want to copy the desktop scripts, units and snapshot hook directly without the wizard:

```bash
./install.sh
```

Requirements, configuration files, dual-boot setup and recovery steps are documented in the
[wiki](https://github.com/m3lody-a/FeatheryOneOS/wiki).

## License

[PolyForm Strict 1.0.0](LICENSE.md) for project code. Third-party patches and files keep their own
licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
