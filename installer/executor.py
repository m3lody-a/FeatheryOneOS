"""Action planner, backup/restore manager, and multi-distro executor."""
from __future__ import annotations

from dataclasses import dataclass
import datetime as dt
import getpass
import io
import json
import os
from pathlib import Path
import pkgutil
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import threading
from typing import Callable
import urllib.request

from installer.catalog import (
    MANGOHUD_STARTER_CONF,
    PRIME_WRAPPER_SCRIPT,
    SetupConfig,
    build_fsr_env_content,
    build_fsr_wrapper_script,
    build_input_lua,
    build_monitor_preset_conf,
    build_monitors_lua,
    needs_rpmfusion,
    resolve_distro_packages,
)
from installer.debloat import (
    OLD_DESKTOP_USER_UNITS,
    build_remove_old_packages_cmd,
    detect_power_daemon_conflict,
    detect_removable_old_packages,
)
from installer.distro import (
    SUPPORTED_FAMILIES,
    build_install_commands,
    check_arch_multilib,
    check_build_toolchain,
    check_hyprland_pkg_versions,
)
from installer.dm import apply_login_session_root, detect_display_manager
from installer.i18n import Translator


LogCallback = Callable[[str], None]
ProgressCallback = Callable[[int, int, str], None]


@dataclass
class StepAction:
    key: str
    title: str
    preview: str
    needs_root: bool
    runner: Callable[[bool, LogCallback], None]


def _timestamp() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S")


RELEASE_TAG = "v2.2.0"
REPO_URL = "https://github.com/m3lody-a/FeatheryOneOS.git"
TARBALL_URL = f"https://github.com/m3lody-a/FeatheryOneOS/archive/refs/tags/{RELEASE_TAG}.tar.gz"

CONFLICTING_USER_UNITS: tuple[str, ...] = OLD_DESKTOP_USER_UNITS

REQUIRED_FONTS: list[tuple[str, str, str]] = [
    (
        "Material Symbols Rounded",
        "MaterialSymbolsRounded.ttf",
        "https://raw.githubusercontent.com/google/material-design-icons/master/variablefont/MaterialSymbolsRounded%5BFILL%2CGRAD%2Copsz%2Cwght%5D.ttf",
    ),
    (
        "Rubik",
        "Rubik-Variable.ttf",
        "https://raw.githubusercontent.com/googlefonts/rubik/main/fonts/variable/Rubik%5Bwght%5D.ttf",
    ),
    (
        "CaskaydiaCove Nerd Font",
        "CaskaydiaCoveNerdFont-Regular.ttf",
        "https://github.com/ryanoasis/nerd-fonts/raw/v3.3.0/patched-fonts/CascadiaCode/CaskaydiaCoveNerdFont-Regular.ttf",
    ),
    (
        "CaskaydiaCove Nerd Font",
        "CaskaydiaCoveNerdFont-Bold.ttf",
        "https://github.com/ryanoasis/nerd-fonts/raw/v3.3.0/patched-fonts/CascadiaCode/CaskaydiaCoveNerdFont-Bold.ttf",
    ),
]


def is_valid_repo_dir(path: Path | None) -> bool:
    if path is None:
        return False
    return (path / "install.sh").is_file() and (path / "desktop").is_dir() and (path / "core").is_dir()


def fetch_repository(target_dir: Path, dry_run: bool, log: LogCallback) -> None:
    if is_valid_repo_dir(target_dir):
        if (target_dir / ".git").is_dir() and shutil.which("git"):
            run_cmd(["git", "-C", str(target_dir), "fetch", "--tags", "--quiet"], needs_root=False, dry_run=dry_run, log=log)
            if not dry_run:
                has_tag = subprocess.run(
                    ["git", "-C", str(target_dir), "rev-parse", "--verify", "--quiet", f"refs/tags/{RELEASE_TAG}"],
                    capture_output=True,
                    check=False,
                )
                if has_tag.returncode == 0:
                    run_cmd(
                        ["git", "-C", str(target_dir), "checkout", "--quiet", "--force", f"refs/tags/{RELEASE_TAG}"],
                        needs_root=False,
                        dry_run=False,
                        log=log,
                    )
                    log(f"Updated FeatheryOneOS files at {target_dir} to {RELEASE_TAG}")
                else:
                    log(f"Tag {RELEASE_TAG} not on remote yet; updating {target_dir} from main branch.")
                    fetch_main = subprocess.run(
                        ["git", "-C", str(target_dir), "fetch", "--depth", "1", "origin", "main", "--quiet"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if fetch_main.returncode == 0:
                        run_cmd(
                            ["git", "-C", str(target_dir), "checkout", "--quiet", "--force", "FETCH_HEAD"],
                            needs_root=False,
                            dry_run=False,
                            log=log,
                        )
                        log(f"Updated FeatheryOneOS files at {target_dir} to latest main")
                    else:
                        log(f"Could not fetch origin/main; keeping existing checkout at {target_dir}")
        else:
            log(f"Using existing FeatheryOneOS files at {target_dir}")
        return

    if dry_run:
        log(f"[DRY-RUN] fetch {REPO_URL} ({RELEASE_TAG}) -> {target_dir}")
        return

    target_dir.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("git"):
        if target_dir.exists():
            shutil.rmtree(target_dir)
        res = subprocess.run(
            ["git", "clone", "--depth", "1", "--branch", RELEASE_TAG, REPO_URL, str(target_dir)],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            log(f"Cloned FeatheryOneOS {RELEASE_TAG} to {target_dir}")
            return
        log(f"Tag {RELEASE_TAG} not yet published on remote; falling back to default branch clone.")
        if target_dir.exists():
            shutil.rmtree(target_dir)
        run_cmd(["git", "clone", "--depth", "1", REPO_URL, str(target_dir)], needs_root=False, dry_run=False, log=log)
        return

    log(f"Downloading {TARBALL_URL} ...")
    with urllib.request.urlopen(TARBALL_URL, timeout=60) as resp:
        raw = resp.read()
    tmp_extract = target_dir.with_name(f".featheryoneos-extract-{os.getpid()}")
    if tmp_extract.exists():
        shutil.rmtree(tmp_extract)
    tmp_extract.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
        tf.extractall(tmp_extract, filter="data")
    subdirs = [p for p in tmp_extract.iterdir() if p.is_dir()]
    src_root = subdirs[0] if len(subdirs) == 1 else tmp_extract
    if target_dir.exists():
        shutil.rmtree(target_dir)
    shutil.move(str(src_root), str(target_dir))
    shutil.rmtree(tmp_extract, ignore_errors=True)
    for script in (
        target_dir / "install.sh",
        target_dir / "core/install.sh",
        target_dir / "core/switch.sh",
        target_dir / "core/glass-build.sh",
        target_dir / "desktop/game-monitor/install.sh",
    ):
        if script.is_file():
            os.chmod(script, 0o755)
    log(f"Extracted FeatheryOneOS to {target_dir}")


def _backups_root(home: Path | None = None) -> Path:
    return (home or Path.home()) / ".local/share/featheryone"


def list_backups(home: Path | None = None) -> list[Path]:
    root = _backups_root(home)
    if not root.is_dir():
        return []
    return sorted(
        [p for p in root.iterdir() if p.is_dir() and p.name.startswith("backup-")],
        key=lambda p: p.name,
        reverse=True,
    )


def backup_existing_paths(
    home_dir: Path,
    rel_paths: list[str],
    *,
    dry_run: bool,
    log: LogCallback,
    stamp: str | None = None,
) -> Path | None:
    ts = stamp or _timestamp()
    backup_dir = _backups_root(home_dir) / f"backup-{ts}"
    existing = [rel for rel in rel_paths if (home_dir / rel).exists()]
    if not existing:
        return None
    if dry_run:
        log(f"[DRY-RUN] backup {len(existing)} existing path(s) -> {backup_dir}")
        return backup_dir
    for rel in existing:
        src = home_dir / rel
        dst = backup_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir() and not src.is_symlink():
            shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst, follow_symlinks=False)
    log(f"Backed up {len(existing)} existing config path(s) to {backup_dir}")
    return backup_dir


def restore_backup(
    timestamp: str | None,
    *,
    home: Path | None = None,
    log: LogCallback = print,
) -> tuple[bool, Path | None, list[str]]:
    home_dir = home or Path.home()
    backups = list_backups(home_dir)
    if not backups:
        return False, None, []
    avail = [b.name.removeprefix("backup-") for b in backups]
    chosen: Path | None = None
    if not timestamp or timestamp == "latest":
        chosen = backups[0]
    else:
        norm = timestamp.removeprefix("backup-")
        for b in backups:
            if b.name == f"backup-{norm}" or b.name == timestamp:
                chosen = b
                break
    if chosen is None:
        return False, None, avail

    count = 0
    for src in sorted(chosen.rglob("*")):
        if src.is_dir() and not src.is_symlink():
            continue
        rel = src.relative_to(chosen)
        dst = home_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() or dst.is_symlink():
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        shutil.copy2(src, dst, follow_symlinks=False)
        count += 1
    log(f"Restored {count} file(s) from {chosen}")
    return True, chosen, avail


def write_file_safely(path: Path, content: str, mode: int, dry_run: bool, log: LogCallback) -> None:
    if dry_run:
        log(f"[DRY-RUN] write {path} (mode {oct(mode)}, {len(content)} bytes)")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        bak = path.with_name(f"{path.name}.bak-{_timestamp()}")
        shutil.copy2(path, bak)
        log(f"Backed up existing {path} -> {bak}")
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(content, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)
    log(f"Wrote {path}")


def _write_profile_file(path: Path, content: str, mode: int, dry_run: bool, log: LogCallback) -> None:
    """Write a profile file after directory-level backup has already run."""
    if dry_run:
        log(f"[DRY-RUN] install {path} (mode {oct(mode)})")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(content, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


_ROOT_WORKER_CODE = r"""
import json, os, subprocess, sys
for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    req = json.loads(raw)
    if req.get("op") == "quit":
        break
    cmd = req["cmd"]
    cwd = req.get("cwd")
    env = dict(os.environ)
    env.update(req.get("env") or {})
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(json.dumps({"line": line.rstrip("\n")}) + "\n")
        sys.stdout.flush()
    rc = proc.wait()
    sys.stdout.write(json.dumps({"rc": rc}) + "\n")
    sys.stdout.flush()
"""


class _PkexecRootSession:
    """Single-prompt pkexec worker for GUI runs without passwordless sudo."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[str] | None = None

    def start(self) -> None:
        self._proc = subprocess.Popen(
            ["pkexec", sys.executable, "-u", "-c", _ROOT_WORKER_CODE],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

    def run(self, cmd: list[str], cwd: Path | None, log: LogCallback) -> None:
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        req = {
            "op": "run",
            "cmd": cmd,
            "cwd": str(cwd) if cwd else None,
            "env": {
                "HOME": os.environ.get("HOME", str(Path.home())),
                "XDG_CONFIG_HOME": os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")),
                "XDG_CACHE_HOME": os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache")),
                "XDG_DATA_HOME": os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share")),
            },
        }
        self._proc.stdin.write(json.dumps(req) + "\n")
        self._proc.stdin.flush()
        for raw in self._proc.stdout:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                log(raw.rstrip("\n"))
                continue
            if "line" in msg:
                log(str(msg["line"]))
            elif "rc" in msg:
                rc = int(msg["rc"])
                if rc != 0:
                    raise RuntimeError(f"Command exited with status {rc}: {' '.join(shlex.quote(c) for c in cmd)}")
                return
        raise RuntimeError("Privileged helper closed unexpectedly (authentication cancelled or failed).")

    def close(self) -> None:
        if self._proc is None:
            return
        try:
            if self._proc.stdin:
                self._proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
                self._proc.stdin.flush()
                self._proc.stdin.close()
        except OSError:
            pass
        try:
            self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        try:
            if self._proc.stdout:
                self._proc.stdout.close()
        except OSError:
            pass
        self._proc = None


_ACTIVE_ROOT_SESSION: _PkexecRootSession | None = None


def _privilege_prefix() -> list[str]:
    if os.geteuid() == 0:
        return []
    check = subprocess.run(["sudo", "-n", "true"], capture_output=True, check=False)
    if check.returncode == 0:
        return ["sudo", "-n"]
    if sys.stdin.isatty():
        return ["sudo"]
    if shutil.which("pkexec"):
        return ["pkexec"]
    return ["sudo"]


def _augmented_env(home_dir: Path | None = None) -> dict[str, str]:
    env = dict(os.environ)
    hd = home_dir or Path.home()
    extra = ["/usr/local/bin", str(hd / ".local/bin"), str(hd / ".cargo/bin")]
    cur = env.get("PATH", "")
    parts = [p for p in cur.split(":") if p]
    for p in reversed(extra):
        if p not in parts:
            parts.insert(0, p)
    env["PATH"] = ":".join(parts)
    return env


def run_cmd(cmd: list[str], *, needs_root: bool, dry_run: bool, log: LogCallback, cwd: Path | None = None) -> None:
    if needs_root and not dry_run and _ACTIVE_ROOT_SESSION is not None and os.geteuid() != 0:
        shown = " ".join(shlex.quote(c) for c in cmd)
        log(f"$ [root] {shown}")
        _ACTIVE_ROOT_SESSION.run(cmd, cwd, log)
        return

    full_cmd = (_privilege_prefix() + cmd) if needs_root else list(cmd)
    shown = " ".join(shlex.quote(c) for c in full_cmd)
    if dry_run:
        where = f" (in {cwd})" if cwd else ""
        log(f"[DRY-RUN] $ {shown}{where}")
        return
    log(f"$ {shown}")
    with subprocess.Popen(
        full_cmd,
        cwd=str(cwd) if cwd else None,
        env=_augmented_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    ) as proc:
        assert proc.stdout is not None
        for line in proc.stdout:
            log(line.rstrip("\n"))
        rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"Command exited with status {rc}: {shown}")


def _dnf_install_cmd(pkgs: list[str]) -> list[str]:
    cmds = build_install_commands("fedora", pkgs)
    return cmds[0] if cmds else ["dnf", "install", "-y", *pkgs]


def _update_dualboot_toml(existing: str, win_mount: str, win_user: str, hdd: str) -> str:
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    lines_block = [
        "[dual_boot]",
        f'windows_mount = "{esc(win_mount)}"',
        f'windows_user = "{esc(win_user)}"',
        "discord_devtools_port = 9223",
    ]
    if hdd.strip():
        lines_block.append(f'hdd = "{esc(hdd.strip())}"')
    new_section = "\n".join(lines_block) + "\n"

    pattern = re.compile(r"(?ms)^\[dual_boot\]\s*\n.*?(?=^\[|\Z)")
    if pattern.search(existing):
        return pattern.sub(new_section + "\n", existing).rstrip() + "\n"
    sep = "\n\n" if existing.strip() else ""
    return existing.rstrip() + sep + new_section


def _selected_build_components(cfg: SetupConfig) -> list[str]:
    comps: list[str] = []
    if cfg.install_hyprland_stack or cfg.build_hyprland_source:
        comps.extend(
            [
                "wayland-protocols",
                "hyprwayland-scanner",
                "hyprutils",
                "hyprlang",
                "hyprcursor",
                "hyprgraphics",
                "hyprland-protocols",
                "hyprwire",
                "lua",
                "aquamarine",
                "hyprtoolkit",
                "Hyprland",
                "hypridle",
                "xdg-desktop-portal-hyprland",
                "quickshell",
            ]
        )
    if cfg.install_caelestia_shell:
        for name in ("quickshell", "libcava", "m3shapes", "caelestia-shell", "caelestia-cli"):
            if name not in comps:
                comps.append(name)
    if cfg.install_waywallen:
        if "waywallen" not in comps:
            comps.append("waywallen")
    return comps


def _install_required_fonts(home_dir: Path, dry_run: bool, log: LogCallback) -> None:
    font_dir = home_dir / ".local/share/fonts/featheryone"
    installed_families = ""
    if not dry_run and shutil.which("fc-list"):
        res = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, check=False)
        installed_families = res.stdout.lower()

    downloaded = 0
    for family, filename, url in REQUIRED_FONTS:
        target = font_dir / filename
        if not dry_run and (target.is_file() or family.lower() in installed_families):
            log(f"Font already available: {family}")
            continue
        if dry_run:
            log(f"[DRY-RUN] download font {filename} -> {target}")
            continue
        font_dir.mkdir(parents=True, exist_ok=True)
        try:
            log(f"Downloading font {filename} ...")
            with urllib.request.urlopen(url, timeout=45) as resp:
                data = resp.read()
            target.write_bytes(data)
            downloaded += 1
        except Exception as exc:
            log(f"Warning: could not download font {filename} ({exc}); continuing.")

    if not dry_run and downloaded > 0 and shutil.which("fc-cache"):
        run_cmd(["fc-cache", "-f", str(font_dir)], needs_root=False, dry_run=False, log=log)


def _waywallen_has_wallpaper(home_dir: Path) -> bool:
    db = home_dir / ".local/share/waywallen/waywallen-v2.db"
    cfg_toml = home_dir / ".config/waywallen/config.toml"
    if not db.is_file() or not cfg_toml.is_file():
        return False
    try:
        text = cfg_toml.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return "last_wallpaper" in text


def _guard_conflicting_user_units(home_dir: Path, dry_run: bool, log: LogCallback) -> None:
    """Prevent pre-existing shells/bars/wallpaper units from colliding with FeatheryOne."""
    systemd_dir = home_dir / ".config/systemd/user"
    is_real_home = home_dir == Path.home()
    if not systemd_dir.is_dir() and not is_real_home:
        return
    enabled_names: set[str] = set()
    if systemd_dir.is_dir():
        for wants_dir in systemd_dir.glob("*.wants"):
            if not wants_dir.is_dir():
                continue
            for item in wants_dir.iterdir():
                enabled_names.add(item.name)
    for unit in CONFLICTING_USER_UNITS:
        sys_unit = is_real_home and (
            Path("/usr/lib/systemd/user", unit).is_file()
            or Path("/usr/local/lib/systemd/user", unit).is_file()
        )
        if not ((systemd_dir / unit).exists() or unit in enabled_names or sys_unit):
            continue
        dropin = systemd_dir / f"{unit}.d/featheryone-exclude.conf"
        content = (
            "[Unit]\n"
            "# Avoid colliding with Caelestia/Waywallen when inside FeatheryOne (Hyprland).\n"
            "ConditionEnvironment=!FEATHERYONE_SESSION=1\n"
        )
        _write_profile_file(dropin, content, 0o644, dry_run, log)
        if not dry_run:
            log(f"Guarded conflicting unit {unit} against FEATHERYONE_SESSION=1")


def _enable_user_units(home_dir: Path, unit_targets: list[tuple[str, str]], dry_run: bool, log: LogCallback) -> None:
    systemd_dir = home_dir / ".config/systemd/user"
    if dry_run:
        log(f"[DRY-RUN] enable {len(unit_targets)} user systemd unit(s)")
        return
    for unit, target in unit_targets:
        unit_file = systemd_dir / unit
        if not unit_file.is_file():
            continue
        wants_dir = systemd_dir / f"{target}.wants"
        wants_dir.mkdir(parents=True, exist_ok=True)
        link = wants_dir / unit
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(f"../{unit}")
    if shutil.which("systemctl"):
        bus = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, check=False)
        if bus.returncode == 0:
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, check=False)
            for unit, _ in unit_targets:
                subprocess.run(["systemctl", "--user", "enable", unit], capture_output=True, check=False)
            log("Reloaded and enabled user systemd units.")
        else:
            log("Created user systemd .wants symlinks (will activate on graphical login).")


def _install_desktop_profile(
    cfg: SetupConfig,
    repo_dir: Path,
    home_dir: Path,
    dry_run: bool,
    log: LogCallback,
) -> None:
    profile_dir = repo_dir / "desktop/profile"
    if not dry_run and not profile_dir.is_dir():
        raise RuntimeError(f"Desktop profile directory missing: {profile_dir}")

    backup_rels: list[str] = []
    if cfg.install_hyprland_stack:
        backup_rels.extend(
            [
                ".config/hypr/hyprland.lua",
                ".config/hypr/gaming.lua",
                ".config/hypr/hypridle.conf",
                ".config/hypr/xdph.conf",
                ".config/hypr/input.lua",
            ]
        )
    if cfg.install_caelestia_shell:
        backup_rels.extend([".config/caelestia/shell.json", ".config/caelestia/cli.json"])
    if cfg.install_waywallen:
        backup_rels.append(".config/waywallen/config.toml")
    if cfg.install_kitty_config:
        backup_rels.append(".config/kitty/kitty.conf")
    if cfg.install_app_theme_sync:
        backup_rels.extend(
            [
                ".config/gtk-3.0/settings.ini",
                ".config/gtk-4.0/settings.ini",
                ".config/qtengine/config.json",
                ".config/fastfetch/config.jsonc",
                ".config/xdg-desktop-portal/hyprland-portals.conf",
            ]
        )

    backup_existing_paths(home_dir, backup_rels, dry_run=dry_run, log=log)

    home_str = str(home_dir)

    def _copy_text(src_rel: str, dst_rel: str, mode: int = 0o644, expand_home: bool = False) -> None:
        src = profile_dir / src_rel
        dst = home_dir / dst_rel
        if dry_run:
            log(f"[DRY-RUN] install {dst}")
            return
        text = src.read_text(encoding="utf-8")
        if expand_home:
            text = text.replace("__HOME__", home_str)
        _write_profile_file(dst, text, mode, False, log)

    if cfg.install_hyprland_stack:
        _copy_text("hypr/hyprland.lua", ".config/hypr/hyprland.lua")
        _copy_text("hypr/gaming.lua", ".config/hypr/gaming.lua")
        _copy_text("hypr/hypridle.conf", ".config/hypr/hypridle.conf")
        _copy_text("hypr/xdph.conf", ".config/hypr/xdph.conf", expand_home=True)
        _write_profile_file(
            home_dir / ".config/hypr/input.lua",
            build_input_lua(
                cfg.kb_layout,
                cfg.kb_variant,
                natural_scroll=cfg.touchpad_natural_scroll,
                tap_to_click=cfg.touchpad_tap_to_click,
                numlock_by_default=cfg.numlock_by_default,
            ),
            0o644,
            dry_run,
            log,
        )
        mon_lua = home_dir / ".config/hypr/monitors.lua"
        _write_profile_file(mon_lua, build_monitors_lua(cfg), 0o644, dry_run, log)

    if cfg.install_caelestia_shell:
        _copy_text("caelestia/shell.json", ".config/caelestia/shell.json", expand_home=True)
        _copy_text("caelestia/cli.json", ".config/caelestia/cli.json", expand_home=True)
        if not dry_run and (not cfg.install_waywallen or not _waywallen_has_wallpaper(home_dir)):
            shell_path = home_dir / ".config/caelestia/shell.json"
            try:
                shell_data = json.loads(shell_path.read_text(encoding="utf-8"))
                if isinstance(shell_data, dict):
                    bg = shell_data.setdefault("background", {})
                    if isinstance(bg, dict):
                        bg["enabled"] = True
                        bg["wallpaperEnabled"] = True
                    _write_profile_file(
                        shell_path,
                        json.dumps(shell_data, indent=4, ensure_ascii=False) + "\n",
                        0o644,
                        False,
                        log,
                    )
                    log("Enabled Caelestia wallpaper fallback until a Waywallen wallpaper is chosen.")
            except (OSError, json.JSONDecodeError):
                pass

    if cfg.install_waywallen:
        _copy_text("waywallen/config.toml", ".config/waywallen/config.toml")

    if cfg.install_kitty_config:
        _copy_text("kitty/kitty.conf", ".config/kitty/kitty.conf")
        _copy_text("bashrc.d/featheryone-colors.sh", ".config/bashrc.d/featheryone-colors.sh")
        bashrc = home_dir / ".bashrc"
        hook = '[ -r "$HOME/.config/bashrc.d/featheryone-colors.sh" ] && source "$HOME/.config/bashrc.d/featheryone-colors.sh"'
        if dry_run:
            log(f"[DRY-RUN] ensure colour sequence hook in {bashrc}")
        else:
            existing_rc = bashrc.read_text(encoding="utf-8", errors="replace") if bashrc.is_file() else ""
            if "featheryone-colors.sh" not in existing_rc:
                with bashrc.open("a", encoding="utf-8") as fh:
                    if existing_rc and not existing_rc.endswith("\n"):
                        fh.write("\n")
                    fh.write(f"\n# FeatheryOneOS dynamic terminal colours\n{hook}\n")

    if cfg.install_app_theme_sync:
        _copy_text("gtk-3.0/settings.ini", ".config/gtk-3.0/settings.ini")
        _copy_text("gtk-4.0/settings.ini", ".config/gtk-4.0/settings.ini")
        _copy_text("qtengine/config.json", ".config/qtengine/config.json")
        _copy_text("fastfetch/config.jsonc", ".config/fastfetch/config.jsonc")
        _copy_text("xdg-desktop-portal/hyprland-portals.conf", ".config/xdg-desktop-portal/hyprland-portals.conf")
        _copy_text("millennium/quick.css", ".config/millennium/quick.css")

        # Install cosmic-theme-sync sources and a safe wrapper
        cosmic_src = profile_dir / "cosmic-theme-sync"
        cosmic_dst = home_dir / ".local/opt/cosmic-theme-sync"
        if dry_run:
            log(f"[DRY-RUN] copy cosmic-theme-sync source -> {cosmic_dst}")
        elif cosmic_src.is_dir():
            cosmic_dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(cosmic_src, cosmic_dst, dirs_exist_ok=True)
            wrapper = (
                "#!/usr/bin/env bash\n"
                "set -euo pipefail\n"
                'BIN="$HOME/.local/opt/cosmic-theme-sync/target/release/cosmic-theme-sync"\n'
                'if [[ -x "$BIN" ]]; then exec "$BIN" "$@"; fi\n'
                'echo "cosmic-theme-sync: binary not built or COSMIC Files not installed; skipping."\n'
                "exit 0\n"
            )
            _write_profile_file(home_dir / ".local/bin/cosmic-theme-sync", wrapper, 0o755, False, log)

        # Install systemd user units
        unit_src_root = profile_dir / "systemd/user"
        unit_dst_root = home_dir / ".config/systemd/user"
        if dry_run:
            log(f"[DRY-RUN] install systemd user units -> {unit_dst_root}")
        elif unit_src_root.is_dir():
            for src_file in sorted(unit_src_root.rglob("*")):
                if src_file.is_dir():
                    continue
                rel = src_file.relative_to(unit_src_root)
                _write_profile_file(unit_dst_root / rel, src_file.read_text(encoding="utf-8"), 0o644, False, log)

        _enable_user_units(
            home_dir,
            [
                ("wallpaper-sync.path", "graphical-session.target"),
                ("theme-palette-sync.path", "graphical-session.target"),
                ("caelestia-icon-refresh.path", "hyprland-session.target"),
                ("sni-watcher.service", "default.target"),
            ],
            dry_run,
            log,
        )

    if cfg.isolate_old_desktop and (cfg.install_hyprland_stack or cfg.install_caelestia_shell or cfg.install_waywallen):
        _guard_conflicting_user_units(home_dir, dry_run, log)
        if not dry_run and shutil.which("systemctl"):
            bus = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, check=False)
            if bus.returncode == 0:
                subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, check=False)

    if cfg.install_desktop_scripts:
        bin_src = profile_dir / "bin"
        bin_dst = home_dir / ".local/bin"
        if dry_run:
            log(f"[DRY-RUN] install desktop scripts -> {bin_dst}")
        elif bin_src.is_dir():
            bin_dst.mkdir(parents=True, exist_ok=True)
            for script in sorted(bin_src.iterdir()):
                if not script.is_file():
                    continue
                target = bin_dst / script.name
                shutil.copy2(script, target)
                os.chmod(target, 0o755)
            log(f"Installed desktop scripts into {bin_dst}")

    if cfg.install_default_wallpaper:
        wp_src = profile_dir / "wallpapers"
        wp_dst = home_dir / ".local/share/featheryone/wallpapers"
        if dry_run:
            log(f"[DRY-RUN] install default wallpapers -> {wp_dst} and derive initial palette")
        elif wp_src.is_dir():
            wp_dst.mkdir(parents=True, exist_ok=True)
            for wp in sorted(wp_src.glob("*.png")):
                shutil.copy2(wp, wp_dst / wp.name)
            log(f"Installed default wallpapers into {wp_dst}")
            default_wp = wp_dst / "featheryone-default.png"
            scheme_tool = home_dir / ".local/bin/caelestia-scheme-from-waywallen"
            if default_wp.is_file() and scheme_tool.is_file():
                tool_env = _augmented_env(home_dir)
                res = subprocess.run(
                    [str(scheme_tool), "--image", str(default_wp)],
                    env=tool_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if res.returncode == 0:
                    log(res.stdout.strip() or "Derived initial palette from default wallpaper.")
                    for helper in ("caelestia-hypr-theme", "kitty-theme-sync", "caelestia-kde-theme"):
                        hp = home_dir / ".local/bin" / helper
                        if hp.is_file():
                            subprocess.run([str(hp)], env=tool_env, capture_output=True, check=False)
                else:
                    log(f"Initial palette derivation skipped ({res.stderr.strip() or 'caelestia not ready yet'}).")
            wp_state_file = home_dir / ".local/state/caelestia/wallpaper/path.txt"
            if default_wp.is_file() and not wp_state_file.is_file():
                _write_profile_file(wp_state_file, str(default_wp) + "\n", 0o644, False, log)


def build_plan(cfg: SetupConfig, tr: Translator, repo_dir: Path, home: Path | None = None) -> list[StepAction]:
    family = cfg.effective_family()
    if family not in SUPPORTED_FAMILIES:
        return []

    home_dir = home or Path.home()
    if home is not None:
        config_home = home_dir / ".config"
    else:
        config_home = Path(os.environ.get("XDG_CONFIG_HOME") or (home_dir / ".config"))
    feathery_cfg_dir = config_home / "featheryone"
    local_bin = home_dir / ".local/bin"
    standalone = not is_valid_repo_dir(repo_dir)
    effective_repo = (home_dir / ".local/share/featheryone/FeatheryOneOS") if standalone else repo_dir
    w, h = cfg.parse_resolution()

    actions: list[StepAction] = []

    # 1. RPM Fusion on standard Fedora when needed
    if needs_rpmfusion(cfg):
        fed_ver = cfg.fedora_version
        if not fed_ver and shutil.which("rpm"):
            rpm_res = subprocess.run(["rpm", "-E", "%fedora"], capture_output=True, text=True, check=False)
            fed_ver = rpm_res.stdout.strip()
        fed_ver = fed_ver or "44"
        free_url = f"https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-{fed_ver}.noarch.rpm"
        nonfree_url = f"https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-{fed_ver}.noarch.rpm"
        title = tr.t("sum_plan_rpmfusion")

        def _do_rpmfusion(dry: bool, log: LogCallback) -> None:
            if not dry:
                q1 = subprocess.run(["rpm", "-q", "rpmfusion-free-release"], capture_output=True, check=False)
                q2 = subprocess.run(["rpm", "-q", "rpmfusion-nonfree-release"], capture_output=True, check=False)
                if q1.returncode == 0 and q2.returncode == 0:
                    log("RPM Fusion Free and Nonfree are already enabled.")
                    return
            run_cmd(["dnf", "install", "-y", free_url, nonfree_url], needs_root=True, dry_run=dry, log=log)

        actions.append(StepAction("rpmfusion", title, f"dnf install -y {free_url} {nonfree_url}", True, _do_rpmfusion))

    # 2. Distro Packages
    pkgs = resolve_distro_packages(cfg)
    if pkgs:
        pm_name = {"fedora": "DNF", "arch": "pacman", "debian": "APT"}[family]
        preview_list = ", ".join(pkgs[:8]) + (f" (+{len(pkgs) - 8} more)" if len(pkgs) > 8 else "")
        title = tr.t("sum_plan_pkg", pm=pm_name, count=len(pkgs), pkgs=preview_list)
        cmds = build_install_commands(family, pkgs)
        preview_cmd = " && ".join(" ".join(c) for c in cmds)

        def _do_pkgs(dry: bool, log: LogCallback) -> None:
            install_pkgs = list(pkgs)
            if family == "arch" and not dry:
                if any(p.startswith("lib32-") for p in install_pkgs) and not check_arch_multilib():
                    log(
                        "Warning: [multilib] is disabled in /etc/pacman.conf; skipping lib32-* packages. "
                        "Enable [multilib] in /etc/pacman.conf to install 32-bit Vulkan/OpenGL libraries."
                    )
                    install_pkgs = [p for p in install_pkgs if not p.startswith("lib32-")]
                # Avoid pacman conflicts with already-installed alternative providers.
                if "rust" in install_pkgs:
                    if subprocess.run(["pacman", "-Qq", "rustup"], capture_output=True, check=False).returncode == 0:
                        log("rustup is already installed; skipping conflicting 'rust' package.")
                        install_pkgs = [p for p in install_pkgs if p != "rust"]
                if "power-profiles-daemon" in install_pkgs:
                    for alt in ("tuned-ppd", "tlp"):
                        if subprocess.run(["pacman", "-Qq", alt], capture_output=True, check=False).returncode == 0:
                            log(f"{alt} is already installed; skipping conflicting 'power-profiles-daemon' package.")
                            install_pkgs = [p for p in install_pkgs if p != "power-profiles-daemon"]
                            break
            if family == "debian" and not dry:
                cmds_all = build_install_commands(family, install_pkgs)
                # Run dpkg --add-architecture and apt-get update first, then filter optional packages with no candidate
                for pre_cmd in cmds_all[:-1]:
                    run_cmd(pre_cmd, needs_root=True, dry_run=False, log=log)
                optional_apt = {"gamescope", "gamemode", "mangohud", "lutris", "wine", "winetricks", "timeshift", "fastfetch", "btop", "restic", "flatpak", "swappy", "python3-gi"}
                filtered: list[str] = []
                for p in install_pkgs:
                    if p == "libfuse2t64":
                        chk = subprocess.run(["apt-cache", "policy", p], capture_output=True, text=True, check=False)
                        if "Candidate: (none)" in chk.stdout or "Candidate:" not in chk.stdout:
                            chk2 = subprocess.run(["apt-cache", "policy", "libfuse2"], capture_output=True, text=True, check=False)
                            if "Candidate:" in chk2.stdout and "Candidate: (none)" not in chk2.stdout:
                                log("Using 'libfuse2' instead of 'libfuse2t64' on this APT release.")
                                filtered.append("libfuse2")
                            else:
                                log("Warning: neither libfuse2t64 nor libfuse2 has a candidate; skipping.")
                            continue
                    if p in optional_apt:
                        chk = subprocess.run(["apt-cache", "policy", p], capture_output=True, text=True, check=False)
                        if "Candidate: (none)" in chk.stdout or "Candidate:" not in chk.stdout:
                            log(f"Warning: optional APT package '{p}' has no installation candidate in enabled repos; skipping.")
                            continue
                    filtered.append(p)
                if "g++" in filtered:
                    gpp16_chk = subprocess.run(["apt-cache", "policy", "g++-16"], capture_output=True, text=True, check=False)
                    if "Candidate:" in gpp16_chk.stdout and "Candidate: (none)" not in gpp16_chk.stdout:
                        for comp_pkg in ("gcc-16", "g++-16"):
                            if comp_pkg not in filtered:
                                filtered.append(comp_pkg)
                run_cmd(
                    ["env", "DEBIAN_FRONTEND=noninteractive", "apt-get", "install", "-y", *filtered],
                    needs_root=True,
                    dry_run=False,
                    log=log,
                )
                return
            for c in build_install_commands(family, install_pkgs):
                run_cmd(c, needs_root=True, dry_run=dry, log=log)

        actions.append(StepAction("sys_pkgs", title, preview_cmd, True, _do_pkgs))

    # 3. Fetch repository automatically when running from the standalone release binary
    needs_repo_files = (
        cfg.install_desktop_tools
        or cfg.install_game_monitor
        or cfg.install_core_shadow
        or cfg.wants_source_build()
        or cfg.wants_desktop_profile()
        or cfg.enable_dualboot
    )
    if standalone and needs_repo_files:
        fetch_title = tr.t("sum_plan_fetch_repo", tag=RELEASE_TAG, path=str(effective_repo))

        def _do_fetch(dry: bool, log: LogCallback) -> None:
            fetch_repository(effective_repo, dry, log)

        actions.append(StepAction("fetch_repo", fetch_title, f"{REPO_URL} ({RELEASE_TAG}) -> {effective_repo}", False, _do_fetch))

    # 4. Toolchain check + source build of Hyprland, Quickshell, Caelestia, Waywallen
    build_comps = _selected_build_components(cfg)
    if build_comps:
        tc_title = tr.t("sum_plan_toolchain")

        def _do_toolchain(dry: bool, log: LogCallback) -> None:
            if dry:
                log("[DRY-RUN] check g++ >= 16.0, cmake >= 3.27, meson >= 1.2, xkbcommon >= 1.11, libinput >= 1.29")
                return
            ok_tc, tc_errs = check_build_toolchain(require_present=True)
            ok_pkg, pkg_errs = check_hyprland_pkg_versions()
            all_errs = tc_errs + pkg_errs
            if not (ok_tc and ok_pkg):
                raise RuntimeError("Build requirements not met: " + "; ".join(all_errs))
            log("Build toolchain and library versions verified.")

        actions.append(StepAction("toolchain_check", tc_title, "verify g++, cmake, meson, xkbcommon, libinput", False, _do_toolchain))

        comp_preview = ", ".join(build_comps[:6]) + (f" (+{len(build_comps) - 6})" if len(build_comps) > 6 else "")
        sb_title = tr.t("sum_plan_stack_build", components=comp_preview)
        build_cmd = ["python3", "build/build.py", "build", *build_comps, "--install", "--skip-installed", "--no-snapshot"]

        def _do_stack_build(dry: bool, log: LogCallback) -> None:
            use_root_worker = _ACTIVE_ROOT_SESSION is not None and os.geteuid() != 0
            run_cmd(build_cmd, needs_root=use_root_worker, dry_run=dry, log=log, cwd=effective_repo)

        actions.append(StepAction("stack_build", sb_title, " ".join(build_cmd), True, _do_stack_build))

    # 5. Required fonts (Rubik, Material Symbols Rounded, CaskaydiaCove Nerd Font)
    if cfg.install_default_wallpaper or cfg.install_caelestia_shell or cfg.install_kitty_config:
        fonts_title = tr.t("sum_plan_fonts")

        def _do_fonts(dry: bool, log: LogCallback) -> None:
            _install_required_fonts(home_dir, dry, log)

        actions.append(StepAction("fonts_install", fonts_title, str(home_dir / ".local/share/fonts/featheryone"), False, _do_fonts))

    # 6. Brave via Flathub if selected
    if cfg.browser == "brave":
        title = tr.t("sum_plan_flatpak_brave")

        def _do_brave(dry: bool, log: LogCallback) -> None:
            run_cmd(
                ["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", "https://dl.flathub.org/repo/flathub.flatpakrepo"],
                needs_root=False,
                dry_run=dry,
                log=log,
            )
            run_cmd(
                ["flatpak", "install", "--user", "-y", "flathub", "com.brave.Browser"],
                needs_root=False,
                dry_run=dry,
                log=log,
            )

        actions.append(StepAction("brave_flatpak", title, "flatpak install --user -y flathub com.brave.Browser", False, _do_brave))

    # 7. Hybrid NVIDIA PRIME offload wrapper
    if cfg.gpu_profile == "hybrid" and cfg.install_gpu_drivers:
        title = tr.t("sum_plan_prime")
        prime_path = local_bin / "feathery-prime-run"

        def _do_prime(dry: bool, log: LogCallback) -> None:
            write_file_safely(prime_path, PRIME_WRAPPER_SCRIPT, 0o755, dry, log)

        actions.append(StepAction("prime_wrapper", title, str(prime_path), False, _do_prime))

    # 8. Real FSR configuration
    if cfg.enable_fsr:
        title = tr.t("sum_plan_fsr", sharpness=cfg.fsr_sharpness)
        env_path = config_home / "environment.d/60-featheryone-fsr.conf"
        wrapper_path = local_bin / "feathery-fsr"

        def _do_fsr(dry: bool, log: LogCallback) -> None:
            write_file_safely(env_path, build_fsr_env_content(cfg.fsr_sharpness), 0o644, dry, log)
            script = build_fsr_wrapper_script(w, h, cfg.monitor_hz, cfg.fsr_sharpness, cfg.enable_vrr, cfg.enable_hdr)
            write_file_safely(wrapper_path, script, 0o755, dry, log)

        actions.append(StepAction("fsr", title, f"{env_path} + {wrapper_path}", False, _do_fsr))

    # 9. Starter MangoHud config
    if cfg.install_mangohud:
        title = tr.t("sum_plan_mangohud")
        mh_path = config_home / "MangoHud/MangoHud.conf"

        def _do_mangohud(dry: bool, log: LogCallback) -> None:
            if mh_path.exists():
                log(f"Kept existing {mh_path}")
                return
            write_file_safely(mh_path, MANGOHUD_STARTER_CONF, 0o644, dry, log)

        actions.append(StepAction("mangohud_conf", title, str(mh_path), False, _do_mangohud))

    # 10. Monitor preset snippet
    mon_conf_path = feathery_cfg_dir / "monitors-preset.conf"
    mon_title = tr.t("sum_plan_monitor_conf")

    def _do_mon_conf(dry: bool, log: LogCallback) -> None:
        write_file_safely(mon_conf_path, build_monitor_preset_conf(cfg), 0o644, dry, log)

    actions.append(StepAction("monitor_conf", mon_title, str(mon_conf_path), False, _do_mon_conf))

    # 11. FeatheryOne settings.json
    glass_val = "liquido" if cfg.enable_liquid_glass else "padrao"
    settings_title = tr.t("sum_plan_settings", preset=cfg.theme_preset, glass=glass_val)
    settings_path = feathery_cfg_dir / "settings.json"

    def _do_settings(dry: bool, log: LogCallback) -> None:
        current: dict[str, object] = {}
        if settings_path.is_file():
            try:
                loaded = json.loads(settings_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    current = loaded
            except (OSError, json.JSONDecodeError):
                current = {}
        current["palette.saturation"] = 1.25 if cfg.theme_preset == "vivid" else 1.0
        current["palette.contrast"] = 1.05 if cfg.theme_preset == "vivid" else 1.0
        current["appearance.glass"] = glass_val
        current["session.userAutostart"] = bool(cfg.preserve_user_autostart)
        content = json.dumps(current, indent=2, ensure_ascii=False) + "\n"
        write_file_safely(settings_path, content, 0o644, dry, log)

    actions.append(StepAction("settings_json", settings_title, str(settings_path), False, _do_settings))

    # 12. Starter local.json & capture.list
    if cfg.create_starter_configs:
        starter_title = tr.t("sum_plan_starter")
        local_json_path = feathery_cfg_dir / "local.json"
        capture_path = feathery_cfg_dir / "capture.list"

        def _do_starter(dry: bool, log: LogCallback) -> None:
            if not local_json_path.exists():
                starter_local = {
                    "repo": str(effective_repo),
                    "disk_dir": "",
                    "server": "",
                    "server_home": "",
                }
                write_file_safely(local_json_path, json.dumps(starter_local, indent=2) + "\n", 0o600, dry, log)
            else:
                log(f"Kept existing {local_json_path}")
            if not capture_path.exists():
                starter_capture = (
                    "# FeatheryOneOS configuration mirror list (one path or glob per line).\n"
                    "~/.config/featheryone/settings.json\n"
                    "~/.config/featheryone/monitors-preset.conf\n"
                )
                write_file_safely(capture_path, starter_capture, 0o644, dry, log)
            else:
                log(f"Kept existing {capture_path}")

        actions.append(StepAction("starter_configs", starter_title, f"{local_json_path}, {capture_path}", False, _do_starter))

    # 13. Dual-boot manifest section
    if cfg.enable_dualboot:
        db_title = tr.t("sum_plan_dualboot")
        manifest_dst = feathery_cfg_dir / "manifest.toml"
        manifest_src = effective_repo / "core/manifest.toml"

        def _do_dualboot(dry: bool, log: LogCallback) -> None:
            base_text = ""
            if manifest_dst.is_file():
                base_text = manifest_dst.read_text(encoding="utf-8")
            elif manifest_src.is_file():
                base_text = manifest_src.read_text(encoding="utf-8")
            updated = _update_dualboot_toml(
                base_text,
                cfg.dualboot_win_mount.strip() or "/mnt/windows",
                cfg.dualboot_win_user.strip() or "User",
                cfg.dualboot_hdd.strip(),
            )
            write_file_safely(manifest_dst, updated, 0o644, dry, log)

        actions.append(StepAction("dualboot", db_title, str(manifest_dst), False, _do_dualboot))

    # 14. Power daemon conflict resolution + Power profile
    has_pwr_conflict, pwr_svc, ppd_masked = detect_power_daemon_conflict()
    if cfg.optimize_power_daemon and has_pwr_conflict:
        pwr_fix_title = tr.t("sum_plan_power_fix", svc=pwr_svc or "masked power-profiles-daemon")

        def _do_power_fix(dry: bool, log: LogCallback) -> None:
            if pwr_svc:
                run_cmd(["systemctl", "disable", "--now", pwr_svc], needs_root=True, dry_run=dry, log=log)
            if ppd_masked:
                run_cmd(["systemctl", "unmask", "power-profiles-daemon.service"], needs_root=True, dry_run=dry, log=log)
            if shutil.which("powerprofilesctl") or dry:
                run_cmd(["systemctl", "enable", "--now", "power-profiles-daemon.service"], needs_root=True, dry_run=dry, log=log)

        actions.append(StepAction("power_daemon_fix", pwr_fix_title, "systemctl unmask/enable power-profiles-daemon.service", True, _do_power_fix))

    if cfg.power_profile != "keep":
        pwr_title = tr.t("sum_plan_power", profile=cfg.power_profile)

        def _do_power(dry: bool, log: LogCallback) -> None:
            if shutil.which("powerprofilesctl"):
                ppd_map = {
                    "performance": "performance",
                    "balanced": "balanced",
                    "powersave": "power-saver",
                }
                target = ppd_map.get(cfg.power_profile, "balanced")
                if dry:
                    log(f"[DRY-RUN] $ powerprofilesctl set {target}")
                    return
                res = subprocess.run(["powerprofilesctl", "set", target], capture_output=True, text=True, check=False)
                if res.returncode != 0:
                    log(f"powerprofilesctl skipped (daemon inactive in this session): {res.stderr.strip()}")
                else:
                    log(f"Applied power profile: {target}")
            elif shutil.which("tuned-adm"):
                tuned_map = {
                    "performance": "throughput-performance",
                    "balanced": "balanced",
                    "powersave": "powersave",
                }
                target = tuned_map.get(cfg.power_profile, "balanced")
                run_cmd(["tuned-adm", "profile", target], needs_root=True, dry_run=dry, log=log)
            else:
                log("Neither powerprofilesctl nor tuned-adm is installed; skipped power profile step.")

        actions.append(StepAction("power_profile", pwr_title, f"power profile -> {cfg.power_profile}", False, _do_power))

    # 15. FeatheryOneOS desktop tools (./install.sh)
    if cfg.install_desktop_tools:
        with_snaps = cfg.install_snapshots and family == "fedora"
        cmd = ["./install.sh"] if with_snaps else ["./install.sh", "--no-snapshots"]
        shown_cmd = " ".join(cmd)
        desk_title = tr.t("sum_plan_desktop", cmd=shown_cmd)

        def _do_desktop(dry: bool, log: LogCallback) -> None:
            run_cmd(cmd, needs_root=False, dry_run=dry, log=log, cwd=effective_repo)

        actions.append(StepAction("desktop_install", desk_title, shown_cmd, with_snaps, _do_desktop))

    # 16. Desktop visual profile (configs, scripts, units, wallpapers, initial palette)
    if cfg.wants_desktop_profile():
        prof_title = tr.t("sum_plan_profile")

        def _do_profile(dry: bool, log: LogCallback) -> None:
            _install_desktop_profile(cfg, effective_repo, home_dir, dry, log)

        actions.append(StepAction("desktop_profile", prof_title, "desktop/profile -> ~/.config + ~/.local/bin", False, _do_profile))

    # 17. Hyprland game monitor
    if cfg.install_game_monitor:
        gm_title = tr.t("sum_plan_gamemon")
        gm_cmd = ["./install.sh"]
        if cfg.monitor_model.strip():
            gm_cmd.extend(["--main-model", cfg.monitor_model.strip()])

        def _do_gamemon(dry: bool, log: LogCallback) -> None:
            run_cmd(gm_cmd, needs_root=False, dry_run=dry, log=log, cwd=effective_repo / "desktop/game-monitor")

        actions.append(StepAction("game_monitor", gm_title, " ".join(gm_cmd), False, _do_gamemon))

    # 18. Experimental Rust core (shadow mode)
    if cfg.install_core_shadow:
        core_title = tr.t("sum_plan_core")

        def _do_core(dry: bool, log: LogCallback) -> None:
            run_cmd(["./install.sh"], needs_root=False, dry_run=dry, log=log, cwd=effective_repo / "core")

        actions.append(StepAction("core_install", core_title, "core/install.sh", True, _do_core))

    # 19. Display manager default session / optional autologin
    session_available = (
        cfg.install_hyprland_stack
        or cfg.build_hyprland_source
        or Path("/usr/share/wayland-sessions/featheryone.desktop").is_file()
    )
    if (cfg.set_default_session or cfg.enable_autologin) and session_available:
        login_title = tr.t("sum_plan_login_session")
        dm_name = detect_display_manager()
        login_preview = f"{dm_name}: session=featheryone" + (", autologin=on" if cfg.enable_autologin else "")

        def _do_login_session(dry: bool, log: LogCallback) -> None:
            configure_login_session(
                set_default=cfg.set_default_session,
                autologin=cfg.enable_autologin,
                dry_run=dry,
                log=log,
                home_dir=home_dir,
            )

        actions.append(StepAction("login_session", login_title, login_preview, True, _do_login_session))

    # 20. Optional clean-slate removal of old desktop / duplicate compositor packages
    if cfg.remove_old_desktop_pkgs:
        _, old_pkgs = detect_removable_old_packages(family)
        if old_pkgs:
            rem_preview = ", ".join(old_pkgs[:8]) + (f" (+{len(old_pkgs) - 8})" if len(old_pkgs) > 8 else "")
            rem_title = tr.t("sum_plan_remove_old", count=len(old_pkgs), pkgs=rem_preview)
            rem_cmd = build_remove_old_packages_cmd(family, old_pkgs)

            def _do_remove_old(dry: bool, log: LogCallback) -> None:
                if rem_cmd:
                    run_cmd(rem_cmd, needs_root=True, dry_run=dry, log=log)

            actions.append(StepAction("remove_old_desktop", rem_title, " ".join(rem_cmd), True, _do_remove_old))

    return actions


def _current_username_and_uid() -> tuple[str, int]:
    for env_key in ("SUDO_USER", "USER", "LOGNAME"):
        val = os.environ.get(env_key, "").strip()
        if val and val != "root":
            try:
                pw = pwd.getpwnam(val)
                return pw.pw_name, pw.pw_uid
            except KeyError:
                pass
    uid = os.getuid()
    try:
        pw = pwd.getpwuid(uid)
        return pw.pw_name, pw.pw_uid
    except KeyError:
        return getpass.getuser(), uid


def _dm_module_source() -> str:
    local_dm = Path(__file__).resolve().with_name("dm.py")
    if local_dm.is_file():
        return local_dm.read_text(encoding="utf-8")
    raw = pkgutil.get_data("installer", "dm.py")
    if raw is None:
        raise RuntimeError("installer/dm.py not found")
    return raw.decode("utf-8")


def configure_login_session(
    *,
    set_default: bool,
    autologin: bool,
    dry_run: bool,
    log: LogCallback,
    home_dir: Path | None = None,
    root_prefix: Path = Path("/"),
    username: str | None = None,
    uid: int | None = None,
) -> None:
    if not (set_default or autologin):
        return
    resolved_user, resolved_uid = _current_username_and_uid()
    target_user = username or resolved_user
    target_uid = resolved_uid if uid is None else uid
    target_home = home_dir or Path.home()
    dm_name = detect_display_manager(root_prefix)

    if dry_run:
        log(
            f"[DRY-RUN] configure {dm_name} login session for {target_user}: "
            f"default={'featheryone' if set_default else 'unchanged'}, autologin={autologin}"
        )
        return

    if set_default or autologin:
        dmrc_path = target_home / ".dmrc"
        write_file_safely(dmrc_path, "[Desktop]\nSession=featheryone\n", 0o644, False, log)

    if root_prefix != Path("/"):
        for line in apply_login_session_root(
            root_prefix,
            target_user,
            target_uid,
            set_default=set_default,
            autologin=autologin,
        ):
            log(line)
        return

    payload = json.dumps(
        {
            "root_prefix": "/",
            "username": target_user,
            "uid": target_uid,
            "set_default": set_default,
            "autologin": autologin,
        }
    )
    cmd = [sys.executable, "-c", _dm_module_source(), "--apply", payload]
    if _ACTIVE_ROOT_SESSION is not None and os.geteuid() != 0:
        log(f"$ [root] configure display manager ({dm_name}) -> featheryone")
        _ACTIVE_ROOT_SESSION.run(cmd, None, log)
        return

    full_cmd = _privilege_prefix() + cmd
    log(f"$ configure display manager ({dm_name}) -> featheryone")
    proc = subprocess.run(full_cmd, capture_output=True, text=True, check=False)
    for out_line in (proc.stdout + proc.stderr).splitlines():
        if out_line.strip():
            log(out_line.rstrip())
    if proc.returncode != 0:
        raise RuntimeError(f"Display manager configuration exited with status {proc.returncode}")


def trigger_reboot() -> tuple[bool, str]:
    candidates: list[list[str]] = []
    if shutil.which("systemctl"):
        candidates.append(["systemctl", "reboot"])
    if shutil.which("loginctl"):
        candidates.append(["loginctl", "reboot"])
    if shutil.which("pkexec") and shutil.which("systemctl"):
        candidates.append(["pkexec", "systemctl", "reboot"])

    last_err = "no reboot command found"
    for cmd in candidates:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0:
            return True, ""
        last_err = (res.stderr or res.stdout or f"exit {res.returncode}").strip()
    return False, last_err


def trigger_logout() -> tuple[bool, str]:
    candidates: list[list[str]] = []
    if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl"):
        candidates.append(["hyprctl", "eval", "hl.dispatch(hl.dsp.exit())"])
        candidates.append(["hyprctl", "dispatch", "exit"])
    cur_desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    if "KDE" in cur_desktop or os.environ.get("KDE_FULL_SESSION"):
        for qdbus_bin in ("qdbus6", "qdbus", "qdbus-qt6"):
            if shutil.which(qdbus_bin):
                candidates.append([qdbus_bin, "org.kde.Shutdown", "/Shutdown", "logout"])
                break
    if "GNOME" in cur_desktop and shutil.which("gnome-session-quit"):
        candidates.append(["gnome-session-quit", "--logout", "--no-prompt"])
    if "XFCE" in cur_desktop and shutil.which("xfce4-session-logout"):
        candidates.append(["xfce4-session-logout", "--logout"])
    session_id = os.environ.get("XDG_SESSION_ID", "").strip()
    if session_id and shutil.which("loginctl"):
        candidates.append(["loginctl", "terminate-session", session_id])
    elif shutil.which("loginctl"):
        candidates.append(["loginctl", "terminate-user", os.environ.get("USER") or getpass.getuser()])

    last_err = "no logout command found"
    for cmd in candidates:
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0:
            return True, ""
        last_err = (res.stderr or res.stdout or f"exit {res.returncode}").strip()
    return False, last_err


def execute_plan(
    actions: list[StepAction],
    *,
    dry_run: bool,
    on_log: LogCallback,
    on_progress: ProgressCallback | None = None,
) -> None:
    global _ACTIVE_ROOT_SESSION
    total = len(actions)
    if total == 0:
        if on_progress:
            on_progress(0, 0, "")
        return

    stop_keepalive = threading.Event()
    keepalive_thread: threading.Thread | None = None
    root_session: _PkexecRootSession | None = None

    needs_any_root = any(step.needs_root for step in actions)
    if not dry_run and needs_any_root and os.geteuid() != 0:
        nopass = subprocess.run(["sudo", "-n", "true"], capture_output=True, check=False).returncode == 0
        if nopass:
            # Refresh cached sudo credentials in the background so long source builds do not expire mid-run.
            def _keepalive_cached() -> None:
                while not stop_keepalive.wait(45.0):
                    subprocess.run(["sudo", "-n", "-v"], capture_output=True, check=False)

            keepalive_thread = threading.Thread(target=_keepalive_cached, daemon=True)
            keepalive_thread.start()
        elif sys.stdin.isatty():
            on_log("Requesting administrator privileges once via sudo...")
            subprocess.run(["sudo", "-v"], check=True)

            def _keepalive() -> None:
                while not stop_keepalive.wait(45.0):
                    subprocess.run(["sudo", "-n", "-v"], capture_output=True, check=False)

            keepalive_thread = threading.Thread(target=_keepalive, daemon=True)
            keepalive_thread.start()
        elif shutil.which("pkexec"):
            on_log("Requesting administrator privileges once via pkexec...")
            root_session = _PkexecRootSession()
            root_session.start()
            _ACTIVE_ROOT_SESSION = root_session

    log_fh = None
    if not dry_run:
        try:
            state_dir = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local/state")) / "featheryone"
            state_dir.mkdir(parents=True, exist_ok=True)
            log_fh = (state_dir / "last-setup.log").open("w", encoding="utf-8")
        except OSError:
            log_fh = None

    def _tee_log(msg: str) -> None:
        if log_fh is not None:
            try:
                log_fh.write(msg + "\n")
                log_fh.flush()
            except OSError:
                pass
        on_log(msg)

    try:
        for idx, step in enumerate(actions, start=1):
            if on_progress:
                on_progress(idx, total, step.title)
            _tee_log(f"=== [{idx}/{total}] {step.title} ===")
            step.runner(dry_run, _tee_log)
    finally:
        if log_fh is not None:
            try:
                log_fh.close()
            except OSError:
                pass
        stop_keepalive.set()
        if keepalive_thread is not None:
            keepalive_thread.join(timeout=1.0)
        if root_session is not None:
            _ACTIVE_ROOT_SESSION = None
            root_session.close()
