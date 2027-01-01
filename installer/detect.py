"""Hardware and distribution detection with safe fallbacks for any Linux machine."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

from installer.distro import detect_distro_info


@dataclass
class MonitorInfo:
    connector: str
    model: str
    width: int = 1920
    height: int = 1080
    refresh_hz: int = 60
    scale: float = 1.0
    vrr_capable: bool = False
    hdr_capable: bool = False

    @property
    def resolution(self) -> str:
        return f"{self.width}x{self.height}"

    def summary(self) -> str:
        flags: list[str] = []
        if self.vrr_capable:
            flags.append("VRR")
        if self.hdr_capable:
            flags.append("HDR")
        extra = f" [{', '.join(flags)}]" if flags else ""
        scale_str = f", scale {self.scale:g}x" if abs(self.scale - 1.0) >= 0.05 else ""
        label = self.model if self.model and self.model != self.connector else self.connector
        return f"{label} ({self.connector}): {self.width}x{self.height} @ {self.refresh_hz} Hz{scale_str}{extra}"


@dataclass
class SystemProfile:
    distro_family: str = "unsupported"  # "fedora" | "arch" | "debian" | "unsupported"
    distro_id: str = "other"            # "nobara" | "fedora" | "arch" | "debian" | "ubuntu" | "other"
    distro_name: str = "Linux"
    fedora_version: str = ""
    package_manager: str = "none"       # "dnf" | "pacman" | "apt" | "none"
    root_fstype: str = "unknown"
    is_uefi: bool = False
    cpu_model: str = "Unknown CPU"
    cpu_vendor: str = "unknown"         # "amd" | "intel" | "unknown"
    machine_type: str = "desktop"       # "desktop" | "laptop"
    gpu_profile: str = "amd"            # "amd" | "nvidia" | "intel" | "hybrid"
    gpu_names: list[str] = field(default_factory=list)
    monitors: list[MonitorInfo] = field(default_factory=list)
    kb_layout: str = "us"
    kb_variant: str = ""
    touchpad_natural_scroll: bool = True
    touchpad_tap_to_click: bool = True
    numlock_by_default: bool = True
    default_browser: str = ""


LAPTOP_CHASSIS_TYPES = {"8", "9", "10", "11", "14", "30", "31", "32"}


def parse_os_release(text: str) -> tuple[str, str, str]:
    data: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip()] = v.strip().strip('"').strip("'")
    os_id = data.get("ID", "").lower()
    id_like = data.get("ID_LIKE", "").lower().split()
    name = data.get("PRETTY_NAME") or data.get("NAME") or os_id or "Linux"
    ver = data.get("VERSION_ID", "")
    if os_id == "nobara" or "nobara" in name.lower():
        return "nobara", name, ver
    if os_id == "fedora" or ("fedora" in id_like and os_id not in ("nobara", "rhel", "centos")):
        return "fedora", name, ver
    return "other", name, ver


def detect_distro(os_release_path: Path = Path("/etc/os-release")) -> tuple[str, str, str]:
    try:
        return parse_os_release(os_release_path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return "other", "Linux", ""


def detect_keyboard_preferences(
    home_dir: Path | None = None,
    xorg_kb_path: Path = Path("/etc/X11/xorg.conf.d/00-keyboard.conf"),
    vconsole_path: Path = Path("/etc/vconsole.conf"),
) -> tuple[str, str]:
    hd = home_dir or Path.home()
    env_layout = os.environ.get("XKB_DEFAULT_LAYOUT", "").strip()
    env_variant = os.environ.get("XKB_DEFAULT_VARIANT", "").strip()
    if env_layout:
        return env_layout.split(",", 1)[0].strip() or "us", env_variant.split(",", 1)[0].strip()

    # KDE Plasma user keyboard layout (~/.config/kxkbrc)
    kxkb = hd / ".config/kxkbrc"
    if kxkb.is_file():
        layout_val = ""
        variant_val = ""
        try:
            for raw in kxkb.read_text(encoding="utf-8", errors="replace").splitlines():
                s = raw.strip()
                if s.startswith("LayoutList="):
                    layout_val = s.split("=", 1)[1].split(",", 1)[0].strip()
                elif s.startswith("VariantList="):
                    variant_val = s.split("=", 1)[1].split(",", 1)[0].strip()
        except OSError:
            pass
        if layout_val:
            return layout_val, variant_val

    # GNOME input-sources via gsettings when active
    if shutil.which("gsettings") and "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        res = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.input-sources", "sources"],
            capture_output=True,
            text=True,
            check=False,
        )
        m = re.search(r"\('xkb',\s*'([a-zA-Z0-9_+-]+)'\)", res.stdout)
        if m:
            tok = m.group(1)
            if "+" in tok:
                lay, var = tok.split("+", 1)
                return lay, var
            return tok, ""

    # systemd-localed X11 keyboard config
    if xorg_kb_path.is_file():
        lay = ""
        var = ""
        try:
            text = xorg_kb_path.read_text(encoding="utf-8", errors="replace")
            ml = re.search(r'Option\s+"XkbLayout"\s+"([^"]*)"', text)
            mv = re.search(r'Option\s+"XkbVariant"\s+"([^"]*)"', text)
            if ml and ml.group(1).strip():
                lay = ml.group(1).split(",", 1)[0].strip()
            if mv:
                var = mv.group(1).split(",", 1)[0].strip()
        except OSError:
            pass
        if lay:
            return lay, var

    # Console keymap fallback
    try:
        lay = ""
        var = ""
        km = ""
        for line in vconsole_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("XKBLAYOUT="):
                lay = line.split("=", 1)[1].strip().strip('"').strip("'").split(",", 1)[0].strip()
            elif line.startswith("XKBVARIANT="):
                var = line.split("=", 1)[1].strip().strip('"').strip("'").split(",", 1)[0].strip()
            elif line.startswith("KEYMAP="):
                km = line.split("=", 1)[1].strip().strip('"').strip("'").lower()
        if lay:
            return lay, var
        if km.startswith("br"):
            return "br", ""
        if km in ("us-acentos", "us-intl"):
            return "us", "intl"
    except OSError:
        pass
    return "us", ""


def detect_keyboard_layout(vconsole_path: Path = Path("/etc/vconsole.conf")) -> str:
    lay, _ = detect_keyboard_preferences(
        home_dir=Path("/nonexistent"),
        xorg_kb_path=Path("/nonexistent"),
        vconsole_path=vconsole_path,
    )
    return lay


def detect_input_preferences(home_dir: Path | None = None) -> tuple[bool, bool, bool]:
    """Return (natural_scroll, tap_to_click, numlock_by_default) migrated from KDE/GNOME."""
    hd = home_dir or Path.home()
    natural = True
    tap = True
    numlock = True

    kcminput = hd / ".config/kcminputrc"
    if kcminput.is_file():
        try:
            text = kcminput.read_text(encoding="utf-8", errors="replace")
            mn = re.search(r"(?m)^NaturalScroll=(true|false)\s*$", text, re.I)
            if mn:
                natural = mn.group(1).lower() == "true"
            mt = re.search(r"(?m)^TapToClick=(true|false)\s*$", text, re.I)
            if mt:
                tap = mt.group(1).lower() == "true"
            ml = re.search(r"(?m)^NumLock=(\d+)\s*$", text)
            if ml:
                # KDE: 0 = Turn on, 1 = Turn off, 2 = Leave unchanged
                numlock = ml.group(1) != "1"
        except OSError:
            pass
    elif shutil.which("gsettings") and "GNOME" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        rn = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.peripherals.touchpad", "natural-scroll"],
            capture_output=True,
            text=True,
            check=False,
        )
        if rn.stdout.strip() in ("true", "false"):
            natural = rn.stdout.strip() == "true"
        rt = subprocess.run(
            ["gsettings", "get", "org.gnome.desktop.peripherals.touchpad", "tap-to-click"],
            capture_output=True,
            text=True,
            check=False,
        )
        if rt.stdout.strip() in ("true", "false"):
            tap = rt.stdout.strip() == "true"

    return natural, tap, numlock


def detect_default_browser(home_dir: Path | None = None) -> str:
    hd = home_dir or Path.home()
    mimeapps = hd / ".config/mimeapps.list"
    if mimeapps.is_file():
        try:
            for raw in mimeapps.read_text(encoding="utf-8", errors="replace").splitlines():
                s = raw.strip()
                if s.startswith(("x-scheme-handler/https=", "text/html=")):
                    val = s.split("=", 1)[1].split(";", 1)[0].strip()
                    if val:
                        return val.removesuffix(".desktop")
        except OSError:
            pass
    if shutil.which("xdg-settings") and (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        res = subprocess.run(
            ["xdg-settings", "get", "default-web-browser"],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        )
        val = res.stdout.strip()
        if res.returncode == 0 and val:
            return val.removesuffix(".desktop")
    return ""


def detect_root_fstype() -> str:
    if shutil.which("findmnt"):
        res = subprocess.run(
            ["findmnt", "-no", "FSTYPE", "/"],
            capture_output=True,
            text=True,
            check=False,
        )
        fs = res.stdout.strip().splitlines()
        if res.returncode == 0 and fs and fs[0]:
            return fs[0].strip().lower()
    try:
        for line in Path("/proc/mounts").read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[1] == "/":
                return parts[2].lower()
    except OSError:
        pass
    return "unknown"


def parse_cpuinfo(text: str) -> tuple[str, str]:
    model = ""
    vendor = "unknown"
    for line in text.splitlines():
        if ":" not in line:
            continue
        k, v = [p.strip() for p in line.split(":", 1)]
        low = k.lower()
        if low == "model name" and not model:
            model = v
        elif low == "vendor_id" and vendor == "unknown":
            if "amd" in v.lower():
                vendor = "amd"
            elif "intel" in v.lower():
                vendor = "intel"
    if not model:
        model = "Unknown CPU"
    return model, vendor


def detect_cpu(cpuinfo_path: Path = Path("/proc/cpuinfo")) -> tuple[str, str]:
    try:
        return parse_cpuinfo(cpuinfo_path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return "Unknown CPU", "unknown"


def detect_machine_type(
    dmi_chassis: Path = Path("/sys/class/dmi/id/chassis_type"),
    power_dir: Path = Path("/sys/class/power_supply"),
) -> str:
    try:
        chassis = dmi_chassis.read_text(encoding="utf-8").strip()
        if chassis in LAPTOP_CHASSIS_TYPES:
            return "laptop"
    except OSError:
        pass
    if power_dir.is_dir():
        for entry in power_dir.iterdir():
            if entry.name.upper().startswith("BAT"):
                return "laptop"
            try:
                if (entry / "type").read_text(encoding="utf-8").strip().lower() == "battery":
                    return "laptop"
            except OSError:
                continue
    return "desktop"


def classify_gpu_vendors(vendors: set[str]) -> str:
    if not vendors:
        return "amd"
    if "nvidia" in vendors and ("amd" in vendors or "intel" in vendors):
        return "hybrid"
    if "nvidia" in vendors:
        return "nvidia"
    if "amd" in vendors:
        return "amd"
    if "intel" in vendors:
        return "intel"
    return "amd"


def parse_lspci_gpus(lspci_output: str) -> tuple[str, list[str]]:
    vendors: set[str] = set()
    names: list[str] = []
    for line in lspci_output.splitlines():
        if not re.search(r"\b(VGA compatible controller|3D controller|Display controller)\b", line, re.I):
            continue
        desc = line.split(": ", 1)[1].strip() if ": " in line else line.strip()
        names.append(desc)
        low = desc.lower()
        if "[1002:" in low or "amd" in low or "advanced micro devices" in low or "radeon" in low:
            vendors.add("amd")
        if "[10de:" in low or "nvidia" in low or "geforce" in low:
            vendors.add("nvidia")
        if "[8086:" in low or "intel" in low:
            vendors.add("intel")
    return classify_gpu_vendors(vendors), names


def detect_gpus(drm_dir: Path = Path("/sys/class/drm")) -> tuple[str, list[str]]:
    if shutil.which("lspci"):
        res = subprocess.run(["lspci", "-nn"], capture_output=True, text=True, check=False)
        if res.returncode == 0 and res.stdout.strip():
            profile, names = parse_lspci_gpus(res.stdout)
            if names:
                return profile, names

    vendors: set[str] = set()
    names: list[str] = []
    if drm_dir.is_dir():
        for card in sorted(drm_dir.glob("card[0-9]*")):
            if "-" in card.name:
                continue
            vendor_file = card / "device/vendor"
            try:
                vid = vendor_file.read_text(encoding="utf-8").strip().lower()
            except OSError:
                continue
            if vid == "0x1002":
                vendors.add("amd")
                names.append(f"AMD GPU ({card.name})")
            elif vid == "0x10de":
                vendors.add("nvidia")
                names.append(f"NVIDIA GPU ({card.name})")
            elif vid == "0x8086":
                vendors.add("intel")
                names.append(f"Intel GPU ({card.name})")
    return classify_gpu_vendors(vendors), names


def parse_edid_name(edid: bytes) -> str:
    if len(edid) < 128:
        return ""
    for offset in (54, 72, 90, 108):
        block = edid[offset : offset + 18]
        if len(block) == 18 and block[0:3] == b"\x00\x00\x00" and block[3] in (0xFC, 0xFE):
            raw = block[5:18].decode("ascii", errors="ignore")
            cleaned = raw.split("\n", 1)[0].strip()
            if cleaned:
                return cleaned
    return ""


def parse_edid_max_refresh_hz(edid: bytes, target_w: int = 0, target_h: int = 0) -> int:
    """Extract highest supported refresh rate from EDID detailed timing descriptors."""
    if len(edid) < 128:
        return 60
    best_exact = 0
    best_any = 60

    def _scan_dtd(block: bytes) -> None:
        nonlocal best_exact, best_any
        if len(block) < 18:
            return
        pixel_clock_10khz = block[0] | (block[1] << 8)
        if pixel_clock_10khz == 0:
            return
        h_active = block[2] | ((block[4] & 0xF0) << 4)
        h_blank = block[3] | ((block[4] & 0x0F) << 8)
        v_active = block[5] | ((block[7] & 0xF0) << 4)
        v_blank = block[6] | ((block[7] & 0x0F) << 8)
        h_total = h_active + h_blank
        v_total = v_active + v_blank
        if h_total <= 0 or v_total <= 0 or h_active < 320 or v_active < 200:
            return
        hz = round((pixel_clock_10khz * 10000.0) / (h_total * v_total))
        if 24 <= hz <= 540:
            if hz > best_any:
                best_any = hz
            if target_w and target_h and h_active == target_w and v_active == target_h and hz > best_exact:
                best_exact = hz

    for offset in (54, 72, 90, 108):
        _scan_dtd(edid[offset : offset + 18])

    num_ext = edid[126] if len(edid) > 126 else 0
    for ext_idx in range(1, num_ext + 1):
        base = ext_idx * 128
        if len(edid) < base + 128:
            break
        ext = edid[base : base + 128]
        if ext[0] == 0x02 and ext[2] >= 4:
            dtd_start = ext[2]
            pos = dtd_start
            while pos + 18 <= 127:
                if ext[pos] == 0 and ext[pos + 1] == 0:
                    break
                _scan_dtd(ext[pos : pos + 18])
                pos += 18

    return best_exact or best_any


def _read_user_display_overrides(home_dir: Path | None = None) -> dict[str, tuple[int, float]]:
    """Read saved (refresh_hz, scale) per connector from KDE KScreen or GNOME monitors.xml."""
    hd = home_dir or Path.home()
    overrides: dict[str, tuple[int, float]] = {}

    # KDE KScreen (~/.local/share/kscreen/*)
    kscreen_dir = hd / ".local/share/kscreen"
    if kscreen_dir.is_dir():
        files = sorted(
            [p for p in kscreen_dir.iterdir() if p.is_file() and not p.name.startswith(".")],
            key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
            reverse=True,
        )
        for kf in files[:4]:
            try:
                items = json.loads(kf.read_text(encoding="utf-8", errors="replace"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict) or item.get("enabled") is False:
                    continue
                meta = item.get("metadata") or {}
                name = str(meta.get("name") or item.get("name") or "").strip()
                if not name or name in overrides:
                    continue
                mode = item.get("mode") or {}
                hz = round(float(mode.get("refresh") or 0.0))
                scale = float(item.get("scale") or 1.0)
                if 24 <= hz <= 540 or 0.5 <= scale <= 4.0:
                    overrides[name] = (hz if 24 <= hz <= 540 else 0, scale if 0.5 <= scale <= 4.0 else 1.0)

    # GNOME ~/.config/monitors.xml
    mon_xml = hd / ".config/monitors.xml"
    if mon_xml.is_file():
        try:
            root = ET.fromstring(mon_xml.read_text(encoding="utf-8", errors="replace"))
            for lm in root.findall(".//logicalmonitor"):
                sc_el = lm.find("scale")
                scale = float(sc_el.text.strip()) if (sc_el is not None and sc_el.text) else 1.0
                for mon in lm.findall("./monitor"):
                    conn_el = mon.find("./monitorspec/connector")
                    rate_el = mon.find("./mode/rate")
                    conn = conn_el.text.strip() if (conn_el is not None and conn_el.text) else ""
                    hz = round(float(rate_el.text.strip())) if (rate_el is not None and rate_el.text) else 0
                    if conn and conn not in overrides:
                        overrides[conn] = (hz if 24 <= hz <= 540 else 0, scale if 0.5 <= scale <= 4.0 else 1.0)
        except (OSError, ET.ParseError, ValueError):
            pass

    return overrides


def parse_hyprctl_monitors(raw_json: str) -> list[MonitorInfo]:
    try:
        items = json.loads(raw_json)
    except json.JSONDecodeError:
        return []
    out: list[MonitorInfo] = []
    if not isinstance(items, list):
        return out
    for m in items:
        if not isinstance(m, dict) or m.get("disabled"):
            continue
        name = str(m.get("name") or "")
        if name.upper().startswith(("FALLBACK", "HEADLESS")):
            continue
        model = str(m.get("model") or m.get("description") or name).strip()
        width = int(m.get("width") or 1920)
        height = int(m.get("height") or 1080)
        hz_val = float(m.get("refreshRate") or 60.0)
        scale_val = float(m.get("scale") or 1.0)
        avail = " ".join(str(x) for x in (m.get("availableModes") or []))
        max_hz = round(hz_val)
        for hit in re.findall(r"@([0-9]+(?:\.[0-9]+)?)Hz", avail):
            try:
                cand = round(float(hit))
                if cand > max_hz:
                    max_hz = cand
            except ValueError:
                pass
        vrr = bool(m.get("vrr")) or max_hz >= 100
        hdr = str(m.get("colorManagementPreset") or "srgb").lower() in ("hdr", "edid") or "10" in str(m.get("currentFormat") or "")
        out.append(
            MonitorInfo(
                connector=name or "Monitor-1",
                model=model or name or "Monitor",
                width=width,
                height=height,
                refresh_hz=max(30, round(hz_val)),
                scale=scale_val if 0.5 <= scale_val <= 4.0 else 1.0,
                vrr_capable=vrr,
                hdr_capable=hdr,
            )
        )
    out.sort(key=lambda item: (item.refresh_hz, item.width * item.height), reverse=True)
    return out


def detect_drm_monitors(
    drm_dir: Path = Path("/sys/class/drm"),
    home_dir: Path | None = None,
) -> list[MonitorInfo]:
    out: list[MonitorInfo] = []
    if not drm_dir.is_dir():
        return out
    user_overrides = _read_user_display_overrides(home_dir)
    for conn in sorted(drm_dir.glob("card[0-9]*-*")):
        status_file = conn / "status"
        try:
            if status_file.read_text(encoding="utf-8").strip().lower() != "connected":
                continue
        except OSError:
            continue
        short_conn = conn.name.split("-", 1)[1] if "-" in conn.name else conn.name
        width, height = 1920, 1080
        modes_file = conn / "modes"
        try:
            modes = [m.strip() for m in modes_file.read_text(encoding="utf-8").splitlines() if m.strip()]
            if modes:
                match = re.match(r"^(\d+)x(\d+)", modes[0])
                if match:
                    width, height = int(match.group(1)), int(match.group(2))
        except OSError:
            pass
        model = ""
        edid_hz = 60
        edid_file = conn / "edid"
        try:
            edid_bytes = edid_file.read_bytes()
            model = parse_edid_name(edid_bytes)
            edid_hz = parse_edid_max_refresh_hz(edid_bytes, width, height)
        except OSError:
            pass
        ovr_hz, ovr_scale = user_overrides.get(short_conn, (0, 1.0))
        final_hz = ovr_hz if ovr_hz >= 24 else edid_hz
        vrr_capable = False
        vrr_file = conn / "vrr_capable"
        if vrr_file.is_file():
            try:
                vrr_capable = vrr_file.read_text(encoding="utf-8").strip() == "1"
            except OSError:
                pass
        out.append(
            MonitorInfo(
                connector=short_conn,
                model=model or short_conn,
                width=width,
                height=height,
                refresh_hz=final_hz,
                scale=ovr_scale,
                vrr_capable=vrr_capable or final_hz >= 100,
                hdr_capable=False,
            )
        )
    out.sort(key=lambda item: (item.refresh_hz, item.width * item.height), reverse=True)
    return out


def detect_monitors() -> list[MonitorInfo]:
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
        res = subprocess.run(["hyprctl", "monitors", "-j"], capture_output=True, text=True, check=False)
        if res.returncode == 0 and res.stdout.strip():
            mons = parse_hyprctl_monitors(res.stdout)
            if mons:
                return mons
    return detect_drm_monitors()


def detect_system() -> SystemProfile:
    dinfo = detect_distro_info()
    root_fs = detect_root_fstype()
    is_uefi = Path("/sys/firmware/efi").is_dir()
    cpu_model, cpu_vendor = detect_cpu()
    machine_type = detect_machine_type()
    gpu_profile, gpu_names = detect_gpus()
    monitors = detect_monitors()
    kb_layout, kb_variant = detect_keyboard_preferences()
    nat_scroll, tap_click, numlock = detect_input_preferences()
    def_browser = detect_default_browser()
    return SystemProfile(
        distro_family=dinfo.family,
        distro_id=dinfo.distro_id,
        distro_name=dinfo.distro_name,
        fedora_version=dinfo.version_id,
        package_manager=dinfo.package_manager,
        root_fstype=root_fs,
        is_uefi=is_uefi,
        cpu_model=cpu_model,
        cpu_vendor=cpu_vendor,
        machine_type=machine_type,
        gpu_profile=gpu_profile,
        gpu_names=gpu_names,
        monitors=monitors,
        kb_layout=kb_layout,
        kb_variant=kb_variant,
        touchpad_natural_scroll=nat_scroll,
        touchpad_tap_to_click=tap_click,
        numlock_by_default=numlock,
        default_browser=def_browser,
    )
