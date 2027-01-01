"""Session isolation, old-desktop cleanup, power conflict checks, and preflight validations."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import socket
import subprocess

from installer.catalog import SetupConfig
from installer.detect import SystemProfile
from installer.distro import SUPPORTED_FAMILIES, check_arch_multilib
from installer.i18n import Translator


OLD_DESKTOP_USER_UNITS: tuple[str, ...] = (
    "noctalia-shell.service",
    "wallpaperengine.service",
    "waybar.service",
    "hyprpaper.service",
    "swww.service",
    "swww-daemon.service",
    "swaync.service",
    "mako.service",
    "dunst.service",
    "hypridle.service",
    "plasma-xdg-desktop-portal-kde.service",
    "plasma-plasmashell.service",
    "plasma-krunner.service",
    "plasma-kded6.service",
    "plasma-polkit-agent.service",
    "plasma-powerdevil.service",
    "plasma-baloorunner.service",
    "plasma-gmenudbusmenuproxy.service",
    "plasma-xembedsniproxy.service",
    "kde-baloo.service",
    "tracker-miner-fs-3.service",
    "localsearch-3.service",
    "evolution-addressbook-factory.service",
    "evolution-calendar-factory.service",
    "evolution-source-registry.service",
    "goa-daemon.service",
    "gvfs-goa-volume-monitor.service",
)

PROTECTED_PACKAGES: frozenset[str] = frozenset(
    {
        "sddm",
        "gdm",
        "gdm3",
        "lightdm",
        "plasma-login-manager",
        "polkit-kde-agent",
        "polkit-kde",
        "polkit-kde-agent-1",
        "breeze",
        "breeze-icons",
        "breeze-icon-theme",
        "breeze-cursors",
        "breeze-cursor-theme",
        "breeze-gtk",
        "breeze-gtk-gtk3",
        "breeze-gtk-gtk4",
        "breeze-gtk-theme",
        "qqc2-breeze-style",
        "pavucontrol-qt",
        "xdg-desktop-portal",
        "xdg-desktop-portal-gtk",
        "kitty",
        "networkmanager",
        "NetworkManager",
        "pipewire",
        "wireplumber",
        "upower",
        "power-profiles-daemon",
        "bluez",
        "systemd",
        "dbus",
        "dbus-broker",
        "mesa",
        "gtk4",
        "python",
        "python3",
        "python-gobject",
        "python3-gobject",
        "python3-gi",
    }
)

CANDIDATE_OLD_PACKAGES: dict[str, list[tuple[str, tuple[str, ...]]]] = {
    "arch": [
        (
            "Duplicate Hyprland / Noctalia packages",
            (
                "cachyos-hypr-noctalia",
                "noctalia-shell",
                "noctalia-qs",
                "xdg-desktop-portal-hyprland",
                "hyprland-guiutils",
                "hypridle",
                "hyprlock",
                "hyprland",
            ),
        ),
        (
            "KDE Plasma workspace shell",
            (
                "plasma-meta",
                "plasma-welcome",
                "plasma-sdk",
                "discover",
                "flatpak-kcm",
                "plasma-browser-integration",
                "plasma-disks",
                "plasma-firewall",
                "plasma-systemmonitor",
                "plasma-thunderbolt",
                "plasma-vault",
                "plasma-nm",
                "plasma-pa",
                "powerdevil",
                "kscreenlocker",
                "kscreen",
                "milou",
                "baloo-widgets",
                "plasma-desktop",
                "plasma-workspace",
                "kwin",
                "xdg-desktop-portal-kde",
            ),
        ),
        (
            "GNOME / XFCE / Cinnamon shells",
            (
                "gnome-shell",
                "gnome-software",
                "gnome-tour",
                "xdg-desktop-portal-gnome",
                "xfce4-session",
                "xfce4-panel",
                "xfdesktop",
                "xfwm4",
                "cinnamon",
            ),
        ),
    ],
    "fedora": [
        (
            "Duplicate distro Hyprland packages",
            ("xdg-desktop-portal-hyprland", "hypridle", "hyprlock", "hyprland"),
        ),
        (
            "KDE Plasma / GNOME / XFCE shells",
            (
                "plasma-welcome",
                "plasma-discover",
                "plasma-desktop",
                "plasma-workspace",
                "kwin",
                "xdg-desktop-portal-kde",
                "gnome-shell",
                "gnome-software",
                "gnome-tour",
                "xdg-desktop-portal-gnome",
                "xfce4-session",
                "xfce4-panel",
                "xfdesktop",
            ),
        ),
    ],
    "debian": [
        (
            "Duplicate distro Hyprland packages",
            ("xdg-desktop-portal-hyprland", "hypridle", "hyprlock", "hyprland"),
        ),
        (
            "KDE Plasma / GNOME / XFCE shells",
            (
                "plasma-welcome",
                "plasma-discover",
                "plasma-desktop",
                "plasma-workspace",
                "kwin-wayland",
                "kwin-x11",
                "xdg-desktop-portal-kde",
                "ubuntu-desktop",
                "ubuntu-desktop-minimal",
                "ubuntu-session",
                "gnome-shell",
                "gnome-software",
                "xdg-desktop-portal-gnome",
                "xfce4-session",
                "xfce4-panel",
                "xfdesktop4",
            ),
        ),
    ],
}


def detect_power_daemon_conflict() -> tuple[bool, str, bool]:
    """Return (has_conflict, conflicting_service, ppd_is_masked)."""
    if not shutil.which("systemctl"):
        return False, "", False
    ppd_state = subprocess.run(
        ["systemctl", "is-enabled", "power-profiles-daemon.service"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip().lower()
    ppd_masked = "masked" in ppd_state

    for svc in ("auto-cpufreq.service", "tlp.service"):
        active = subprocess.run(
            ["systemctl", "is-active", svc],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip().lower()
        enabled = subprocess.run(
            ["systemctl", "is-enabled", svc],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip().lower()
        if active == "active" or enabled in ("enabled", "static"):
            return True, svc, ppd_masked

    return ppd_masked, "", ppd_masked


def _is_pkg_installed(family: str, pkg: str) -> bool:
    if family == "arch" and shutil.which("pacman"):
        return subprocess.run(["pacman", "-Qq", pkg], capture_output=True, check=False).returncode == 0
    if family == "fedora" and shutil.which("rpm"):
        return subprocess.run(["rpm", "-q", pkg], capture_output=True, check=False).returncode == 0
    if family == "debian" and shutil.which("dpkg-query"):
        res = subprocess.run(
            ["dpkg-query", "-W", "-f=${Status}", pkg],
            capture_output=True,
            text=True,
            check=False,
        )
        return res.returncode == 0 and "install ok installed" in res.stdout
    return False


def _filter_arch_safe_removals(candidates: list[str]) -> list[str]:
    """Iteratively prune any Arch package required by an installed package outside the candidate set."""
    if not candidates or not shutil.which("pacman"):
        return []
    remaining = [c for c in candidates if c not in PROTECTED_PACKAGES]
    changed = True
    while changed and remaining:
        changed = False
        rem_set = set(remaining)
        keep_next: list[str] = []
        for pkg in remaining:
            res = subprocess.run(
                ["env", "LC_ALL=C", "pacman", "-Qi", pkg],
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                changed = True
                continue
            req_by: list[str] = []
            for line in res.splitlines() if hasattr(res, "splitlines") else res.stdout.splitlines():
                if line.startswith("Required By"):
                    rhs = line.split(":", 1)[1].strip() if ":" in line else ""
                    if rhs and rhs != "None":
                        req_by = [tok.strip() for tok in rhs.split() if tok.strip()]
                    break
            external = [r for r in req_by if r not in rem_set]
            if external:
                changed = True
            else:
                keep_next.append(pkg)
        remaining = keep_next
    return remaining


def detect_removable_old_packages(family: str) -> tuple[list[str], list[str]]:
    """Return (detected_group_labels, safe_packages_to_remove)."""
    if family not in SUPPORTED_FAMILIES:
        return [], []
    groups = CANDIDATE_OLD_PACKAGES.get(family, [])
    labels: list[str] = []
    found: list[str] = []
    for label, pkgs in groups:
        hit = [p for p in pkgs if p not in PROTECTED_PACKAGES and _is_pkg_installed(family, p)]
        if hit:
            labels.append(label)
            for p in hit:
                if p not in found:
                    found.append(p)
    if family == "arch":
        found = _filter_arch_safe_removals(found)
    return labels, found


def build_remove_old_packages_cmd(family: str, pkgs: list[str]) -> list[str]:
    safe = [p for p in pkgs if p and p not in PROTECTED_PACKAGES]
    if not safe:
        return []
    if family == "arch":
        return ["pacman", "-Rs", "--noconfirm", *safe]
    if family == "fedora":
        return ["dnf", "remove", "-y", "--noautoremove", *safe]
    if family == "debian":
        return ["env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "remove", "-y", *safe]
    return []


def check_network_reachable(host: str = "github.com", port: int = 443, timeout: float = 3.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def free_gib(path: Path) -> float:
    probe = path
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(probe)
        return usage.free / (1024 ** 3)
    except OSError:
        return 999.0


def collect_preflight_report(
    cfg: SetupConfig,
    profile: SystemProfile,
    tr: Translator,
    *,
    home_dir: Path | None = None,
    check_live_resources: bool = True,
) -> tuple[list[str], list[str]]:
    """Return (blocking_errors, advisory_warnings) for UI and CLI validation."""
    errors: list[str] = []
    warnings: list[str] = []
    hd = home_dir or Path.home()

    # 1. Input format validations
    try:
        cfg.parse_resolution()
    except ValueError:
        errors.append(tr.t("err_invalid_res", val=cfg.monitor_res))

    if cfg.monitor_hz < 24 or cfg.monitor_hz > 600:
        errors.append(tr.t("err_invalid_hz", val=str(cfg.monitor_hz)))

    try:
        cfg.parse_scale()
    except ValueError:
        errors.append(tr.t("err_invalid_scale", val=str(cfg.monitor_scale)))

    if not re.fullmatch(r"[a-zA-Z]{2,8}(,[a-zA-Z]{2,8})*", (cfg.kb_layout or "").strip()):
        errors.append(tr.t("err_invalid_kb_layout", val=cfg.kb_layout))

    if cfg.kb_variant.strip() and not re.fullmatch(r"[a-zA-Z0-9_,+-]{1,32}", cfg.kb_variant.strip()):
        errors.append(tr.t("err_invalid_kb_variant", val=cfg.kb_variant))

    if cfg.enable_dualboot:
        wm = cfg.dualboot_win_mount.strip()
        if not wm.startswith("/") or len(wm) < 2:
            errors.append(tr.t("err_invalid_win_mount", val=wm))
        if cfg.dualboot_hdd.strip() and not cfg.dualboot_hdd.strip().startswith("/"):
            errors.append(tr.t("err_invalid_hdd_mount", val=cfg.dualboot_hdd))

    if not check_live_resources:
        return errors, warnings

    # 2. Prevent running directly as root with no target user account
    if not cfg.dry_run and os.geteuid() == 0:
        if not (os.environ.get("SUDO_USER") or os.environ.get("PKEXEC_UID")):
            errors.append(tr.t("err_direct_root"))

    # 3. Disk space check
    home_free = free_gib(hd)
    root_free = free_gib(Path("/usr/local"))
    if cfg.wants_source_build():
        if not cfg.dry_run and home_free < 4.5:
            errors.append(tr.t("err_low_disk_home", free=f"{home_free:.1f}", need="4.5"))
        elif home_free < 8.0:
            warnings.append(tr.t("warn_low_disk_home", free=f"{home_free:.1f}"))
        if not cfg.dry_run and root_free < 2.5:
            errors.append(tr.t("err_low_disk_root", free=f"{root_free:.1f}", need="2.5"))
        elif root_free < 5.0:
            warnings.append(tr.t("warn_low_disk_root", free=f"{root_free:.1f}"))

    # 4. Arch multilib check
    if cfg.effective_family() == "arch" and cfg.install_vulkan32 and not check_arch_multilib():
        warnings.append(tr.t("warn_arch_no_multilib"))

    # 5. Power daemon conflict check (auto-cpufreq / tlp / masked power-profiles-daemon)
    has_pwr_conflict, pwr_svc, ppd_masked = detect_power_daemon_conflict()
    if has_pwr_conflict:
        svc_label = pwr_svc or "masked power-profiles-daemon.service"
        if cfg.optimize_power_daemon:
            warnings.append(tr.t("warn_power_conflict_fixing", svc=svc_label))
        else:
            warnings.append(tr.t("warn_power_conflict_kept", svc=svc_label))

    # 6. Old desktop / duplicate compositor packages detection
    old_labels, old_pkgs = detect_removable_old_packages(cfg.effective_family())
    if old_pkgs:
        preview = ", ".join(old_pkgs[:8]) + (f" (+{len(old_pkgs) - 8})" if len(old_pkgs) > 8 else "")
        if cfg.remove_old_desktop_pkgs:
            warnings.append(tr.t("warn_old_pkgs_removing", count=len(old_pkgs), pkgs=preview))
        elif cfg.isolate_old_desktop:
            warnings.append(tr.t("warn_old_pkgs_isolated", count=len(old_pkgs), pkgs=preview))
        else:
            warnings.append(tr.t("warn_old_pkgs_untouched", count=len(old_pkgs), pkgs=preview))

    # 7. Preference migration summary
    kb_summary = f"{cfg.kb_layout}" + (f" ({cfg.kb_variant})" if cfg.kb_variant.strip() else "")
    browser_note = profile.default_browser or "unchanged"
    warnings.append(
        tr.t(
            "info_prefs_preserved",
            kb=kb_summary,
            res=cfg.monitor_res,
            hz=cfg.monitor_hz,
            scale=f"{cfg.monitor_scale:g}",
            browser=browser_note,
        )
    )

    # 8. NVIDIA notice
    if cfg.gpu_profile in ("nvidia", "hybrid"):
        warnings.append(tr.t("warn_nvidia_reboot"))

    return errors, warnings
