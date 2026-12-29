"""Configuration model and distro-aware package/preset catalog for FeatheryOneOS."""
from __future__ import annotations

from dataclasses import dataclass
import re
from installer.detect import SystemProfile


@dataclass
class SetupConfig:
    # Step 1: Hardware
    distro_id: str = "nobara"
    distro_name: str = "Nobara Linux"
    fedora_version: str = "44"
    root_fstype: str = "btrfs"
    machine_type: str = "desktop"     # "desktop" | "laptop"
    cpu_model: str = ""
    gpu_profile: str = "amd"          # "amd" | "nvidia" | "intel" | "hybrid"
    monitor_connector: str = ""
    monitor_model: str = ""
    monitor_res: str = "1920x1080"
    monitor_hz: int = 60
    enable_vrr: bool = False
    enable_hdr: bool = False

    # Step 2: Drivers and Gaming
    install_gpu_drivers: bool = True
    install_vulkan32: bool = True
    enable_fsr: bool = True
    fsr_sharpness: int = 2
    install_gamescope: bool = True
    install_gamemode: bool = True
    install_mangohud: bool = True
    install_gaming_utils: bool = False

    # Step 3: Preferences and Modules
    install_desktop_tools: bool = True
    install_snapshots: bool = True
    install_game_monitor: bool = True
    install_core_shadow: bool = False
    build_hyprland_source: bool = False
    browser: str = "none"             # "none" | "firefox" | "chromium" | "brave"
    install_extra_cli: bool = True
    power_profile: str = "performance"  # "keep" | "performance" | "balanced" | "powersave"
    theme_preset: str = "default"     # "default" | "vivid"
    enable_liquid_glass: bool = False
    create_starter_configs: bool = True
    enable_dualboot: bool = False
    dualboot_win_mount: str = "/mnt/windows"
    dualboot_win_user: str = "User"
    dualboot_hdd: str = ""

    # Step 4: Execution
    dry_run: bool = False

    @classmethod
    def from_profile(cls, profile: SystemProfile) -> "SetupConfig":
        mon = profile.monitors[0] if profile.monitors else None
        is_btrfs = profile.root_fstype == "btrfs"
        default_power = "balanced" if profile.machine_type == "laptop" else "performance"
        return cls(
            distro_id=profile.distro_id,
            distro_name=profile.distro_name,
            fedora_version=profile.fedora_version,
            root_fstype=profile.root_fstype,
            machine_type=profile.machine_type,
            cpu_model=profile.cpu_model,
            gpu_profile=profile.gpu_profile,
            monitor_connector=mon.connector if mon else "",
            monitor_model=mon.model if mon else "",
            monitor_res=mon.resolution if mon else "1920x1080",
            monitor_hz=mon.refresh_hz if mon else 60,
            enable_vrr=mon.vrr_capable if mon else False,
            enable_hdr=mon.hdr_capable if mon else False,
            install_gpu_drivers=profile.distro_id in ("nobara", "fedora"),
            install_vulkan32=profile.distro_id in ("nobara", "fedora"),
            install_snapshots=is_btrfs,
            power_profile=default_power,
        )

    def parse_resolution(self) -> tuple[int, int]:
        m = re.fullmatch(r"\s*(\d{3,5})\s*[xX]\s*(\d{3,5})\s*", self.monitor_res or "")
        if not m:
            raise ValueError(self.monitor_res)
        w, h = int(m.group(1)), int(m.group(2))
        if w < 320 or h < 200:
            raise ValueError(self.monitor_res)
        return w, h


def needs_rpmfusion(cfg: SetupConfig) -> bool:
    if cfg.distro_id != "fedora":
        return False
    if cfg.install_gpu_drivers and cfg.gpu_profile in ("nvidia", "hybrid", "amd"):
        return True
    if cfg.install_gaming_utils:
        return True
    return False


def resolve_dnf_packages(cfg: SetupConfig) -> list[str]:
    """Return deduplicated DNF packages suited to Nobara vs standard Fedora without repo conflicts."""
    if cfg.distro_id not in ("nobara", "fedora"):
        return []

    pkgs: list[str] = ["python3", "jq", "rsync", "git"]
    is_nobara = cfg.distro_id == "nobara"

    if cfg.install_gpu_drivers:
        if cfg.gpu_profile in ("amd", "hybrid"):
            pkgs.extend(["mesa-dri-drivers", "mesa-vulkan-drivers", "vulkan-loader", "vulkan-tools"])
            if is_nobara:
                pkgs.append("mesa-va-drivers")
            else:
                pkgs.append("mesa-va-drivers-freeworld")

        if cfg.gpu_profile in ("intel", "hybrid"):
            pkgs.extend(["mesa-dri-drivers", "mesa-vulkan-drivers", "vulkan-loader", "intel-media-driver"])

        if cfg.gpu_profile in ("nvidia", "hybrid"):
            if is_nobara:
                pkgs.extend(["akmod-nvidia", "nvidia-driver", "nvidia-driver-cuda", "libva-nvidia-driver"])
            else:
                pkgs.extend(["akmod-nvidia", "xorg-x11-drv-nvidia-cuda", "libva-nvidia-driver"])
            if cfg.gpu_profile == "hybrid":
                pkgs.append("switcheroo-control")

    if cfg.install_vulkan32:
        pkgs.extend(["vulkan-loader.i686", "mesa-vulkan-drivers.i686", "mesa-dri-drivers.i686"])
        if cfg.install_gpu_drivers and cfg.gpu_profile in ("nvidia", "hybrid"):
            if is_nobara:
                pkgs.append("nvidia-driver-libs.i686")
            else:
                pkgs.append("xorg-x11-drv-nvidia-libs.i686")

    if cfg.install_gamescope:
        pkgs.append("gamescope")
    if cfg.install_gamemode:
        pkgs.extend(["gamemode", "gamemode.i686"])
    if cfg.install_mangohud:
        pkgs.append("mangohud")
    if cfg.install_gaming_utils:
        pkgs.extend(["steam", "lutris", "wine", "winetricks", "gpu-screen-recorder"])

    if cfg.browser == "firefox":
        pkgs.append("firefox")
    elif cfg.browser == "chromium":
        pkgs.append("chromium")
    elif cfg.browser == "brave":
        pkgs.append("flatpak")

    if cfg.install_extra_cli:
        pkgs.extend(["fastfetch", "btop", "restic", "timeshift", "flatpak"])
    elif cfg.install_snapshots:
        pkgs.append("timeshift")

    if cfg.install_game_monitor or cfg.install_core_shadow:
        pkgs.extend(["cargo", "rust"])

    seen: set[str] = set()
    ordered: list[str] = []
    for p in pkgs:
        if p not in seen:
            seen.add(p)
            ordered.append(p)
    return ordered


def build_fsr_env_content(sharpness: int) -> str:
    clamped = max(0, min(5, int(sharpness)))
    return (
        "# Generated by FeatheryOneOS setup: Proton and Wine fullscreen FSR defaults.\n"
        "WINE_FULLSCREEN_FSR=1\n"
        f"WINE_FULLSCREEN_FSR_STRENGTH={clamped}\n"
    )


def build_fsr_wrapper_script(width: int, height: int, hz: int, sharpness: int, vrr: bool, hdr: bool) -> str:
    clamped = max(0, min(5, int(sharpness)))
    extra_flags: list[str] = []
    if vrr:
        extra_flags.append("--adaptive-sync")
    if hdr:
        extra_flags.append("--hdr-enabled")
    extra_str = (" " + " ".join(extra_flags)) if extra_flags else ""
    return f"""#!/usr/bin/env bash
# FeatheryOneOS FSR game launcher wrapper.
# Usage in Steam launch options: feathery-fsr %command%
# Override output dimensions with FEATHERY_FSR_W, FEATHERY_FSR_H, FEATHERY_FSR_HZ, FEATHERY_FSR_SHARPNESS.
set -euo pipefail

if [[ $# -eq 0 ]]; then
    echo "usage: feathery-fsr <command> [args...]" >&2
    exit 2
fi

W="${{FEATHERY_FSR_W:-{width}}}"
H="${{FEATHERY_FSR_H:-{height}}}"
HZ="${{FEATHERY_FSR_HZ:-{hz}}}"
SHARP="${{FEATHERY_FSR_SHARPNESS:-{clamped}}}"

export WINE_FULLSCREEN_FSR=1
export WINE_FULLSCREEN_FSR_STRENGTH="$SHARP"

if command -v gamescope >/dev/null 2>&1; then
    exec gamescope -W "$W" -H "$H" -r "$HZ" -F fsr --fsr-sharpness "$SHARP"{extra_str} -f -- "$@"
fi

exec "$@"
"""


PRIME_WRAPPER_SCRIPT = """#!/usr/bin/env bash
# FeatheryOneOS NVIDIA PRIME render offload helper for hybrid laptops/desktops.
set -euo pipefail
if [[ $# -eq 0 ]]; then
    echo "usage: feathery-prime-run <command> [args...]" >&2
    exit 2
fi
export __NV_PRIME_RENDER_OFFLOAD=1
export __NV_PRIME_RENDER_OFFLOAD_PROVIDER=NVIDIA-G0
export __GLX_VENDOR_LIBRARY_NAME=nvidia
export __VK_LAYER_NV_optimus=NVIDIA_only
exec "$@"
"""


MANGOHUD_STARTER_CONF = """# FeatheryOneOS starter MangoHud configuration
fps
frametime
gpu_stats
gpu_temp
cpu_stats
cpu_temp
ram
vram
frame_timing=1
position=top-left
toggle_hud=Shift_R+F12
"""


def build_monitor_preset_conf(cfg: SetupConfig) -> str:
    w, h = cfg.parse_resolution()
    target = f"desc:{cfg.monitor_model}" if cfg.monitor_model else (cfg.monitor_connector or "")
    vrr_val = "1" if cfg.enable_vrr else "0"
    bitdepth = ", bitdepth, 10" if cfg.enable_hdr else ""
    cm = ", cm, hdr" if cfg.enable_hdr else ""
    return (
        "# Generated by FeatheryOneOS setup.\n"
        "# Source or adapt this monitor rule in your Hyprland configuration.\n"
        f"monitor = {target}, {w}x{h}@{cfg.monitor_hz}, auto, 1{bitdepth}{cm}\n"
        "\n"
        "misc {\n"
        f"    vrr = {vrr_val}\n"
        "}\n"
    )
