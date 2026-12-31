"""Distribution classification, package resolution, and build toolchain checks."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import pkgutil
import re
import shutil
import subprocess


SUPPORTED_FAMILIES = ("fedora", "arch", "debian")
ALL_FAMILIES = ("fedora", "arch", "debian", "unsupported")

MIN_GPP_VERSION = (16, 0)
MIN_CMAKE_VERSION = (3, 27)
MIN_MESON_VERSION = (1, 2)


@dataclass(frozen=True)
class DistroInfo:
    family: str           # "fedora" | "arch" | "debian" | "unsupported"
    distro_id: str        # e.g. "nobara", "fedora", "arch", "cachyos", "debian", "ubuntu", "other"
    distro_name: str
    version_id: str
    package_manager: str  # "dnf" | "pacman" | "apt" | "none"

    @property
    def is_supported(self) -> bool:
        return self.family in SUPPORTED_FAMILIES


_ARCH_IDS = {"arch", "cachyos", "endeavouros", "manjaro", "garuda", "artix", "arcolinux"}
_DEBIAN_IDS = {"debian", "ubuntu", "pop", "linuxmint", "zorin", "elementary", "kali", "neon"}
_FEDORA_EXCLUDED = {"rhel", "centos", "rocky", "almalinux", "ol"}


def classify_os_release(text: str) -> DistroInfo:
    data: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip()] = v.strip().strip('"').strip("'")

    os_id = data.get("ID", "").lower()
    id_like = set(data.get("ID_LIKE", "").lower().split())
    name = data.get("PRETTY_NAME") or data.get("NAME") or os_id or "Linux"
    ver = data.get("VERSION_ID", "")

    if os_id == "nobara" or "nobara" in name.lower():
        return DistroInfo("fedora", "nobara", name, ver, "dnf")
    if os_id == "fedora" or ("fedora" in id_like and os_id not in _FEDORA_EXCLUDED):
        return DistroInfo("fedora", "fedora", name, ver, "dnf")

    if os_id in _ARCH_IDS or "arch" in id_like:
        return DistroInfo("arch", os_id or "arch", name, ver, "pacman")

    if os_id in _DEBIAN_IDS or "debian" in id_like or "ubuntu" in id_like:
        return DistroInfo("debian", os_id or "debian", name, ver, "apt")

    return DistroInfo("unsupported", os_id or "other", name, ver, "none")


def detect_distro_info(os_release_path: Path = Path("/etc/os-release")) -> DistroInfo:
    try:
        return classify_os_release(os_release_path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return DistroInfo("unsupported", "other", "Linux", "", "none")


def load_packages_catalog() -> dict[str, dict[str, list[str]]]:
    local_path = Path(__file__).resolve().parent / "packages.json"
    if local_path.is_file():
        return json.loads(local_path.read_text(encoding="utf-8"))
    raw = pkgutil.get_data("installer", "packages.json")
    if raw is None:
        raise FileNotFoundError("installer/packages.json not found")
    return json.loads(raw.decode("utf-8"))


def resolve_logical_packages(
    family: str,
    distro_id: str,
    logical_names: list[str],
    catalog: dict[str, dict[str, list[str]]] | None = None,
) -> list[str]:
    if family not in SUPPORTED_FAMILIES:
        return []
    cat = catalog if catalog is not None else load_packages_catalog()
    out: list[str] = []
    seen: set[str] = set()
    for logical in logical_names:
        entry = cat.get(logical)
        if not entry:
            continue
        if distro_id == "nobara" and "nobara" in entry:
            pkgs = entry["nobara"]
        else:
            pkgs = entry.get(family, [])
        for pkg in pkgs:
            if pkg and pkg not in seen:
                seen.add(pkg)
                out.append(pkg)
    return out


def _dnf_skip_flag() -> str:
    if shutil.which("dnf5"):
        return "--skip-unavailable"
    if shutil.which("dnf"):
        ver = subprocess.run(["dnf", "--version"], capture_output=True, text=True, check=False)
        if "dnf5" in ver.stdout.lower():
            return "--skip-unavailable"
    return "--skip-broken"


def build_install_commands(family: str, pkgs: list[str]) -> list[list[str]]:
    if not pkgs or family not in SUPPORTED_FAMILIES:
        return []
    if family == "fedora":
        return [["dnf", "install", "-y", _dnf_skip_flag(), *pkgs]]
    if family == "arch":
        return [["pacman", "-Syu", "--needed", "--noconfirm", *pkgs]]
    if family == "debian":
        cmds: list[list[str]] = []
        if any(p.endswith(":i386") for p in pkgs):
            cmds.append(["dpkg", "--add-architecture", "i386"])
        cmds.append(["apt-get", "update"])
        cmds.append(["env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y", *pkgs])
        return cmds
    return []


def check_arch_multilib(pacman_conf: Path = Path("/etc/pacman.conf")) -> bool:
    """Return True if [multilib] is uncommented in pacman.conf."""
    try:
        text = pacman_conf.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    for line in text.splitlines():
        if line.strip() == "[multilib]":
            return True
    return False


def _parse_version(text: str) -> tuple[int, int] | None:
    m = re.search(r"(\d+)\.(\d+)", text)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def _tool_version(cmd: list[str]) -> tuple[int, int] | None:
    if not shutil.which(cmd[0]):
        return None
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        return None
    return _parse_version(res.stdout + "\n" + res.stderr)


def find_compatible_gpp() -> tuple[str | None, tuple[int, int] | None]:
    """Return the first g++ binary meeting MIN_GPP_VERSION (checks g++, g++-16, g++-17)."""
    best: tuple[str | None, tuple[int, int] | None] = (None, None)
    for cand in ("g++", "g++-16", "g++-17"):
        ver = _tool_version([cand, "-dumpfullversion", "-dumpversion"])
        if ver is None:
            continue
        if ver >= MIN_GPP_VERSION:
            return cand, ver
        if best[1] is None or ver > best[1]:
            best = (cand, ver)
    return best


def check_build_toolchain(*, require_present: bool = False) -> tuple[bool, list[str]]:
    """Verify minimum g++, cmake, and meson versions for Hyprland 0.57.2 and Quickshell.

    When require_present is False (preflight before package install), missing tools are
    ignored and only already-installed tools that are too old are flagged.
    """
    errors: list[str] = []
    gpp_bin, gpp_ver = find_compatible_gpp()
    if gpp_ver is None:
        if require_present:
            errors.append(f"g++ >= {MIN_GPP_VERSION[0]}.{MIN_GPP_VERSION[1]} is required (not found)")
    elif gpp_ver < MIN_GPP_VERSION:
        errors.append(
            f"{gpp_bin} {gpp_ver[0]}.{gpp_ver[1]} is too old; minimum required is "
            f"{MIN_GPP_VERSION[0]}.{MIN_GPP_VERSION[1]} (install g++-16 or use Fedora 44+, Arch, Debian Sid, or Ubuntu 26.04+)"
        )
    checks = [
        ("cmake", ["cmake", "--version"], MIN_CMAKE_VERSION),
        ("meson", ["meson", "--version"], MIN_MESON_VERSION),
    ]
    for name, cmd, min_ver in checks:
        ver = _tool_version(cmd)
        if ver is None:
            if require_present:
                errors.append(f"{name} >= {min_ver[0]}.{min_ver[1]} is required (not found)")
            continue
        if ver < min_ver:
            errors.append(
                f"{name} {ver[0]}.{ver[1]} is too old; minimum required is {min_ver[0]}.{min_ver[1]}"
            )
    return len(errors) == 0, errors


def check_hyprland_pkg_versions() -> tuple[bool, list[str]]:
    """Check minimum system library versions needed to build Hyprland 0.57.2."""
    if not shutil.which("pkg-config"):
        return True, []
    errors: list[str] = []
    reqs = [
        ("xkbcommon", "1.11.0"),
        ("libinput", "1.29"),
    ]
    for pkg, min_ver in reqs:
        exists = subprocess.run(["pkg-config", "--exists", pkg], capture_output=True, check=False)
        if exists.returncode != 0:
            continue
        ok = subprocess.run(
            ["pkg-config", f"--atleast-version={min_ver}", pkg],
            capture_output=True,
            check=False,
        )
        if ok.returncode != 0:
            got = subprocess.run(
                ["pkg-config", "--modversion", pkg],
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()
            errors.append(
                f"{pkg} {got or 'unknown'} is too old for Hyprland 0.57.2 (minimum {min_ver}; "
                "use Fedora 44+, Arch, Debian Sid/Testing, or Ubuntu 26.04+)"
            )
    return len(errors) == 0, errors
