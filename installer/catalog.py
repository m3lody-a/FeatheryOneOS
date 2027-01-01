"""Configuration model and distro-aware package/preset catalog for FeatheryOneOS."""
from __future__ import annotations

from dataclasses import dataclass
import re

from installer.detect import SystemProfile
from installer.distro import SUPPORTED_FAMILIES, resolve_logical_packages


@dataclass
class SetupConfig:
    # Step 1: Hardware
    distro_family: str = "fedora"       # "fedora" | "arch" | "debian" | "unsupported"
    distro_id: str = "nobara"
    distro_name: str = "Nobara Linux"
    fedora_version: str = "44"
    root_fstype: str = "btrfs"
    machine_type: str = "desktop"       # "desktop" | "laptop"
    cpu_model: str = ""
    gpu_profile: str = "amd"            # "amd" | "nvidia" | "intel" | "hybrid"
    monitor_connector: str = ""
    monitor_model: str = ""
    monitor_res: str = "1920x1080"
    monitor_hz: int = 60
    monitor_scale: float = 1.0
    enable_vrr: bool = False
    enable_hdr: bool = False
    kb_layout: str = "us"
    kb_variant: str = ""
    touchpad_natural_scroll: bool = True
    touchpad_tap_to_click: bool = True
    numlock_by_default: bool = True

    # Step 2: Drivers and Gaming
    install_gpu_drivers: bool = True
    install_vulkan32: bool = True
    enable_fsr: bool = True
    fsr_sharpness: int = 2
    install_gamescope: bool = True
    install_gamemode: bool = True
    install_mangohud: bool = True
    install_gaming_utils: bool = False

    # Step 3: Desktop Visual Profile (all enabled by default)
    install_hyprland_stack: bool = True
    install_caelestia_shell: bool = True
    install_waywallen: bool = True
    install_kitty_config: bool = True
    install_app_theme_sync: bool = True
    install_desktop_scripts: bool = True
    install_default_wallpaper: bool = True
    set_default_session: bool = True
    enable_autologin: bool = False
    isolate_old_desktop: bool = True
    preserve_user_autostart: bool = True
    optimize_power_daemon: bool = True
    remove_old_desktop_pkgs: bool = False

    # Step 4: Modules and Preferences
    install_desktop_tools: bool = True
    install_snapshots: bool = True
    install_game_monitor: bool = True
    install_core_shadow: bool = False
    build_hyprland_source: bool = False
    browser: str = "none"               # "none" | "firefox" | "chromium" | "brave"
    install_extra_cli: bool = True
    power_profile: str = "performance"  # "keep" | "performance" | "balanced" | "powersave"
    theme_preset: str = "default"       # "default" | "vivid"
    enable_liquid_glass: bool = False
    create_starter_configs: bool = True
    enable_dualboot: bool = False
    dualboot_win_mount: str = "/mnt/windows"
    dualboot_win_user: str = "User"
    dualboot_hdd: str = ""

    # Step 5: Execution
    dry_run: bool = False

    @classmethod
    def from_profile(cls, profile: SystemProfile) -> "SetupConfig":
        mon = profile.monitors[0] if profile.monitors else None
        is_btrfs = profile.root_fstype == "btrfs"
        default_power = "balanced" if profile.machine_type == "laptop" else "performance"
        family = profile.distro_family
        if family == "unsupported" and profile.distro_id in ("nobara", "fedora"):
            family = "fedora"
        supported = family in SUPPORTED_FAMILIES
        return cls(
            distro_family=family,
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
            monitor_scale=mon.scale if mon else 1.0,
            enable_vrr=mon.vrr_capable if mon else False,
            enable_hdr=mon.hdr_capable if mon else False,
            kb_layout=profile.kb_layout or "us",
            kb_variant=profile.kb_variant or "",
            touchpad_natural_scroll=profile.touchpad_natural_scroll,
            touchpad_tap_to_click=profile.touchpad_tap_to_click,
            numlock_by_default=profile.numlock_by_default,
            install_gpu_drivers=supported,
            install_vulkan32=supported,
            install_snapshots=is_btrfs and family == "fedora",
            power_profile=default_power,
        )

    def apply_profile(self, name: str) -> None:
        if name == "full":
            self.install_hyprland_stack = True
            self.install_caelestia_shell = True
            self.install_waywallen = True
            self.install_kitty_config = True
            self.install_app_theme_sync = True
            self.install_desktop_scripts = True
            self.install_default_wallpaper = True
            self.set_default_session = True
            self.install_desktop_tools = True
            self.install_game_monitor = True
            self.install_extra_cli = True
        elif name == "minimal":
            self.install_hyprland_stack = False
            self.install_caelestia_shell = False
            self.install_waywallen = False
            self.set_default_session = False
            self.enable_autologin = False
            self.install_kitty_config = True
            self.install_app_theme_sync = True
            self.install_desktop_scripts = True
            self.install_default_wallpaper = True
            self.install_desktop_tools = True
            self.install_game_monitor = False

    def effective_family(self) -> str:
        if self.distro_family in SUPPORTED_FAMILIES:
            return self.distro_family
        if self.distro_id in ("nobara", "fedora"):
            return "fedora"
        if self.distro_id in ("arch", "cachyos", "endeavouros", "manjaro"):
            return "arch"
        if self.distro_id in ("debian", "ubuntu", "pop", "linuxmint"):
            return "debian"
        return "unsupported"

    def wants_source_build(self) -> bool:
        return bool(
            self.install_hyprland_stack
            or self.install_caelestia_shell
            or self.install_waywallen
            or self.build_hyprland_source
        )

    def wants_desktop_profile(self) -> bool:
        return bool(
            self.install_hyprland_stack
            or self.install_caelestia_shell
            or self.install_waywallen
            or self.install_kitty_config
            or self.install_app_theme_sync
            or self.install_desktop_scripts
            or self.install_default_wallpaper
        )

    def parse_resolution(self) -> tuple[int, int]:
        m = re.fullmatch(r"\s*(\d{3,5})\s*[xX]\s*(\d{3,5})\s*", self.monitor_res or "")
        if not m:
            raise ValueError(self.monitor_res)
        w, h = int(m.group(1)), int(m.group(2))
        if w < 320 or h < 200:
            raise ValueError(self.monitor_res)
        return w, h

    def parse_scale(self) -> float:
        val = float(self.monitor_scale)
        if not (0.5 <= val <= 4.0):
            raise ValueError(str(self.monitor_scale))
        return round(val, 2)


def needs_rpmfusion(cfg: SetupConfig) -> bool:
    if cfg.distro_id != "fedora" or cfg.effective_family() != "fedora":
        return False
    if cfg.install_gpu_drivers and cfg.gpu_profile in ("nvidia", "hybrid", "amd"):
        return True
    if cfg.install_gaming_utils:
        return True
    return False


def resolve_logical_selection(cfg: SetupConfig) -> list[str]:
    """Return logical package keys needed for the selected configuration."""
    family = cfg.effective_family()
    if family not in SUPPORTED_FAMILIES:
        return []

    keys: list[str] = ["core_base"]

    if cfg.wants_desktop_profile():
        keys.append("desktop_runtime")

    if cfg.install_hyprland_stack or cfg.build_hyprland_source:
        keys.extend(["build_toolchain", "build_hyprland", "build_quickshell_caelestia"])
    elif cfg.install_caelestia_shell:
        keys.extend(["build_toolchain", "build_quickshell_caelestia"])

    if cfg.install_gpu_drivers:
        if cfg.gpu_profile in ("amd", "hybrid"):
            keys.append("gpu_amd")
        if cfg.gpu_profile in ("intel", "hybrid"):
            keys.append("gpu_intel")
        if cfg.gpu_profile in ("nvidia", "hybrid"):
            keys.append("gpu_nvidia")
            if cfg.gpu_profile == "hybrid":
                keys.append("gpu_hybrid_extra")

    if cfg.install_vulkan32:
        keys.append("vulkan_32")
        if cfg.install_gpu_drivers and cfg.gpu_profile in ("nvidia", "hybrid"):
            keys.append("vulkan_32_nvidia")

    if cfg.install_gamescope:
        keys.append("gamescope")
    if cfg.install_gamemode:
        keys.append("gamemode")
    if cfg.install_mangohud:
        keys.append("mangohud")
    if cfg.install_gaming_utils:
        keys.append("gaming_utils")

    if cfg.browser == "firefox":
        keys.append("browser_firefox")
    elif cfg.browser == "chromium":
        keys.append("browser_chromium")
    elif cfg.browser == "brave":
        keys.append("flatpak")

    if cfg.install_extra_cli:
        keys.append("extra_cli")
    elif cfg.install_snapshots:
        keys.append("timeshift")

    if cfg.install_game_monitor or cfg.install_core_shadow:
        keys.append("rust_cargo")

    return keys


def resolve_distro_packages(cfg: SetupConfig) -> list[str]:
    family = cfg.effective_family()
    if family not in SUPPORTED_FAMILIES:
        return []
    return resolve_logical_packages(family, cfg.distro_id, resolve_logical_selection(cfg))


def resolve_dnf_packages(cfg: SetupConfig) -> list[str]:
    """Compatibility helper returning Fedora/Nobara packages for the selected options."""
    if cfg.distro_id not in ("nobara", "fedora"):
        return []
    return resolve_distro_packages(cfg)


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
    model = cfg.monitor_model.strip()
    conn = cfg.monitor_connector.strip()
    if model and model != conn:
        target = f"desc:{model}"
    else:
        target = conn or model
    vrr_val = "1" if cfg.enable_vrr else "0"
    scale = cfg.parse_scale()
    scale_str = f"{scale:g}"
    bitdepth = ", bitdepth, 10" if cfg.enable_hdr else ""
    cm = ", cm, hdr" if cfg.enable_hdr else ""
    return (
        "# Generated by FeatheryOneOS setup.\n"
        "# Source or adapt this monitor rule in your Hyprland configuration.\n"
        f"monitor = {target}, {w}x{h}@{cfg.monitor_hz}, auto, {scale_str}{bitdepth}{cm}\n"
        "\n"
        "misc {\n"
        f"    vrr = {vrr_val}\n"
        "}\n"
    )


def build_monitors_lua(cfg: SetupConfig) -> str:
    w, h = cfg.parse_resolution()
    scale = cfg.parse_scale()
    main_out = cfg.monitor_connector.strip() or (f"desc:{cfg.monitor_model.strip()}" if cfg.monitor_model.strip() else "")
    mode = f"{w}x{h}@{cfg.monitor_hz}"
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    return (
        "-- Generated by FeatheryOneOS setup. featheryd overwrites this when active.\n"
        f'MON_MAIN = "{esc(main_out)}"\n'
        'MON_TOP = ""\n'
        f'MON_MAIN_MODE = "{esc(mode)}"\n'
        'MON_TOP_MODE = ""\n'
        f"MON_MAIN_SCALE = {scale:g}\n"
    )


def build_input_lua(
    kb_layout: str,
    kb_variant: str = "",
    *,
    natural_scroll: bool = True,
    tap_to_click: bool = True,
    numlock_by_default: bool = True,
) -> str:
    safe_lay = re.sub(r"[^a-zA-Z0-9,_-]", "", kb_layout or "us") or "us"
    safe_var = re.sub(r"[^a-zA-Z0-9_,+-]", "", kb_variant or "")
    ns = "true" if natural_scroll else "false"
    tp = "true" if tap_to_click else "false"
    nl = "true" if numlock_by_default else "false"
    return (
        "hl.config({\n"
        "    input = {\n"
        f'        kb_layout = "{safe_lay}",\n'
        f'        kb_variant = "{safe_var}",\n'
        f"        numlock_by_default = {nl},\n"
        "        touchpad = {\n"
        f"            natural_scroll = {ns},\n"
        f"            tap_to_click = {tp},\n"
        "        },\n"
        "    },\n"
        "})\n"
    )
