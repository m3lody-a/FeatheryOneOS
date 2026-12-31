"""Hardware and distribution detection with safe fallbacks for any Linux machine."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from installer.distro import detect_distro_info


@dataclass
class MonitorInfo:
    connector: str
    model: str
    width: int = 1920
    height: int = 1080
    refresh_hz: int = 60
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
        label = self.model if self.model and self.model != self.connector else self.connector
        return f"{label} ({self.connector}): {self.width}x{self.height} @ {self.refresh_hz} Hz{extra}"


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


def detect_keyboard_layout(vconsole_path: Path = Path("/etc/vconsole.conf")) -> str:
    env_layout = os.environ.get("XKB_DEFAULT_LAYOUT", "").strip()
    if env_layout:
        return env_layout.split(",", 1)[0].strip() or "us"
    try:
        for line in vconsole_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line.startswith("XKBLAYOUT="):
                val = line.split("=", 1)[1].strip().strip('"').strip("'")
                if val:
                    return val.split(",", 1)[0].strip() or "us"
            if line.startswith("KEYMAP="):
                km = line.split("=", 1)[1].strip().strip('"').strip("'").lower()
                if km.startswith("br"):
                    return "br"
    except OSError:
        pass
    return "us"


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
        if len(block) == 18 and block[0:3] == b"\x00\x00\x00" and block[3] == 0xFC:
            raw = block[5:18].decode("ascii", errors="ignore")
            cleaned = raw.split("\n", 1)[0].strip()
            if cleaned:
                return cleaned
    return ""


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
                vrr_capable=vrr,
                hdr_capable=hdr,
            )
        )
    out.sort(key=lambda item: (item.refresh_hz, item.width * item.height), reverse=True)
    return out


def detect_drm_monitors(drm_dir: Path = Path("/sys/class/drm")) -> list[MonitorInfo]:
    out: list[MonitorInfo] = []
    if not drm_dir.is_dir():
        return out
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
        edid_file = conn / "edid"
        try:
            model = parse_edid_name(edid_file.read_bytes())
        except OSError:
            pass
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
                refresh_hz=60,
                vrr_capable=vrr_capable,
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
    kb_layout = detect_keyboard_layout()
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
    )
