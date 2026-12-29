"""Action planner and safe executor (with dry-run mode and config backups)."""
from __future__ import annotations

from dataclasses import dataclass
import datetime as dt
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
from typing import Callable
import urllib.request

from installer.catalog import (
    MANGOHUD_STARTER_CONF,
    PRIME_WRAPPER_SCRIPT,
    SetupConfig,
    build_fsr_env_content,
    build_fsr_wrapper_script,
    build_monitor_preset_conf,
    needs_rpmfusion,
    resolve_dnf_packages,
)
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


REPO_URL = "https://github.com/m3lody-a/FeatheryOneOS.git"
TARBALL_URL = "https://github.com/m3lody-a/FeatheryOneOS/archive/refs/heads/main.tar.gz"


def is_valid_repo_dir(path: Path | None) -> bool:
    if path is None:
        return False
    return (path / "install.sh").is_file() and (path / "desktop").is_dir() and (path / "core").is_dir()


def fetch_repository(target_dir: Path, dry_run: bool, log: LogCallback) -> None:
    if is_valid_repo_dir(target_dir):
        if (target_dir / ".git").is_dir() and shutil.which("git"):
            run_cmd(["git", "-C", str(target_dir), "pull", "--ff-only"], needs_root=False, dry_run=dry_run, log=log)
        else:
            log(f"Using existing FeatheryOneOS files at {target_dir}")
        return

    if dry_run:
        log(f"[DRY-RUN] fetch {REPO_URL} -> {target_dir}")
        return

    target_dir.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("git"):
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


def run_cmd(cmd: list[str], *, needs_root: bool, dry_run: bool, log: LogCallback, cwd: Path | None = None) -> None:
    full_cmd = (_privilege_prefix() + cmd) if needs_root else list(cmd)
    shown = " ".join(shlex.quote(c) for c in full_cmd)
    if dry_run:
        where = f" (in {cwd})" if cwd else ""
        log(f"[DRY-RUN] $ {shown}{where}")
        return
    log(f"$ {shown}")
    proc = subprocess.Popen(
        full_cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        log(line.rstrip("\n"))
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f"Command exited with status {rc}: {shown}")


def _dnf_install_cmd(pkgs: list[str]) -> list[str]:
    # DNF5 uses --skip-unavailable; DNF4 uses --skip-broken.
    is_dnf5 = False
    if shutil.which("dnf5"):
        is_dnf5 = True
    elif shutil.which("dnf"):
        ver = subprocess.run(["dnf", "--version"], capture_output=True, text=True, check=False)
        is_dnf5 = "dnf5" in ver.stdout.lower()
    skip_flag = "--skip-unavailable" if is_dnf5 else "--skip-broken"
    return ["dnf", "install", "-y", skip_flag, *pkgs]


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


def build_plan(cfg: SetupConfig, tr: Translator, repo_dir: Path, home: Path | None = None) -> list[StepAction]:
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
        fed_ver = cfg.fedora_version or "$(rpm -E %fedora)"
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

    # 2. DNF Packages
    pkgs = resolve_dnf_packages(cfg)
    if pkgs:
        preview_list = ", ".join(pkgs[:8]) + (f" (+{len(pkgs) - 8} more)" if len(pkgs) > 8 else "")
        title = tr.t("sum_plan_pkg", count=len(pkgs), pkgs=preview_list)

        def _do_pkgs(dry: bool, log: LogCallback) -> None:
            run_cmd(_dnf_install_cmd(pkgs), needs_root=True, dry_run=dry, log=log)

        actions.append(StepAction("dnf_pkgs", title, " ".join(_dnf_install_cmd(pkgs)), True, _do_pkgs))

    # 3. Brave via Flathub if selected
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

    # 4. Hybrid NVIDIA PRIME offload wrapper
    if cfg.gpu_profile == "hybrid" and cfg.install_gpu_drivers:
        title = tr.t("sum_plan_prime")
        prime_path = local_bin / "feathery-prime-run"

        def _do_prime(dry: bool, log: LogCallback) -> None:
            write_file_safely(prime_path, PRIME_WRAPPER_SCRIPT, 0o755, dry, log)

        actions.append(StepAction("prime_wrapper", title, str(prime_path), False, _do_prime))

    # 5. Real FSR configuration (environment.d + feathery-fsr wrapper)
    if cfg.enable_fsr:
        title = tr.t("sum_plan_fsr", sharpness=cfg.fsr_sharpness)
        env_path = config_home / "environment.d/60-featheryone-fsr.conf"
        wrapper_path = local_bin / "feathery-fsr"

        def _do_fsr(dry: bool, log: LogCallback) -> None:
            write_file_safely(env_path, build_fsr_env_content(cfg.fsr_sharpness), 0o644, dry, log)
            script = build_fsr_wrapper_script(w, h, cfg.monitor_hz, cfg.fsr_sharpness, cfg.enable_vrr, cfg.enable_hdr)
            write_file_safely(wrapper_path, script, 0o755, dry, log)

        actions.append(StepAction("fsr", title, f"{env_path} + {wrapper_path}", False, _do_fsr))

    # 6. Starter MangoHud config
    if cfg.install_mangohud:
        title = tr.t("sum_plan_mangohud")
        mh_path = config_home / "MangoHud/MangoHud.conf"

        def _do_mangohud(dry: bool, log: LogCallback) -> None:
            if mh_path.exists():
                log(f"Kept existing {mh_path}")
                return
            write_file_safely(mh_path, MANGOHUD_STARTER_CONF, 0o644, dry, log)

        actions.append(StepAction("mangohud_conf", title, str(mh_path), False, _do_mangohud))

    # 7. Monitor preset snippet
    mon_conf_path = feathery_cfg_dir / "monitors-preset.conf"
    mon_title = tr.t("sum_plan_monitor_conf")

    def _do_mon_conf(dry: bool, log: LogCallback) -> None:
        write_file_safely(mon_conf_path, build_monitor_preset_conf(cfg), 0o644, dry, log)

    actions.append(StepAction("monitor_conf", mon_title, str(mon_conf_path), False, _do_mon_conf))

    # 8. FeatheryOne settings.json (palette + glass)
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
        content = json.dumps(current, indent=2, ensure_ascii=False) + "\n"
        write_file_safely(settings_path, content, 0o644, dry, log)

    actions.append(StepAction("settings_json", settings_title, str(settings_path), False, _do_settings))

    # 9. Starter local.json & capture.list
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

    # 9b. Fetch repository automatically when running from the standalone release binary
    needs_repo_files = (
        cfg.install_desktop_tools
        or cfg.install_game_monitor
        or cfg.install_core_shadow
        or cfg.build_hyprland_source
        or cfg.enable_dualboot
    )
    if standalone and needs_repo_files:
        fetch_title = tr.t("sum_plan_fetch_repo", path=str(effective_repo))

        def _do_fetch(dry: bool, log: LogCallback) -> None:
            fetch_repository(effective_repo, dry, log)

        actions.append(StepAction("fetch_repo", fetch_title, f"{REPO_URL} -> {effective_repo}", False, _do_fetch))

    # 10. Dual-boot manifest section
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

    # 11. Power profile (tuned-adm or powerprofilesctl)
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
                run_cmd(["powerprofilesctl", "set", target], needs_root=False, dry_run=dry, log=log)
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

    # 12. FeatheryOneOS desktop tools (./install.sh)
    if cfg.install_desktop_tools:
        cmd = ["./install.sh"] if cfg.install_snapshots else ["./install.sh", "--no-snapshots"]
        shown_cmd = " ".join(cmd)
        desk_title = tr.t("sum_plan_desktop", cmd=shown_cmd)

        def _do_desktop(dry: bool, log: LogCallback) -> None:
            if cfg.install_snapshots and not dry and os.geteuid() != 0 and sys.stdin.isatty():
                run_cmd(["true"], needs_root=True, dry_run=False, log=log)
            run_cmd(cmd, needs_root=False, dry_run=dry, log=log, cwd=effective_repo)

        actions.append(StepAction("desktop_install", desk_title, shown_cmd, cfg.install_snapshots, _do_desktop))

    # 13. Hyprland game monitor
    if cfg.install_game_monitor:
        gm_title = tr.t("sum_plan_gamemon")
        gm_cmd = ["./install.sh"]
        if cfg.monitor_model.strip():
            gm_cmd.extend(["--main-model", cfg.monitor_model.strip()])

        def _do_gamemon(dry: bool, log: LogCallback) -> None:
            run_cmd(gm_cmd, needs_root=False, dry_run=dry, log=log, cwd=effective_repo / "desktop/game-monitor")

        actions.append(StepAction("game_monitor", gm_title, " ".join(gm_cmd), False, _do_gamemon))

    # 14. Experimental Rust core (shadow mode)
    if cfg.install_core_shadow:
        core_title = tr.t("sum_plan_core")

        def _do_core(dry: bool, log: LogCallback) -> None:
            if not dry and os.geteuid() != 0 and sys.stdin.isatty():
                run_cmd(["true"], needs_root=True, dry_run=False, log=log)
            run_cmd(["./install.sh"], needs_root=False, dry_run=dry, log=log, cwd=effective_repo / "core")

        actions.append(StepAction("core_install", core_title, "core/install.sh", True, _do_core))

    # 15. Reproducible Hyprland source build
    if cfg.build_hyprland_source:
        hb_title = tr.t("sum_plan_hyprbuild")

        def _do_hyprbuild(dry: bool, log: LogCallback) -> None:
            run_cmd(["python3", "build/build.py"], needs_root=False, dry_run=dry, log=log, cwd=effective_repo)

        actions.append(StepAction("hypr_build", hb_title, "python3 build/build.py", False, _do_hyprbuild))

    return actions


def execute_plan(
    actions: list[StepAction],
    *,
    dry_run: bool,
    on_log: LogCallback,
    on_progress: ProgressCallback | None = None,
) -> None:
    total = len(actions)
    if total == 0:
        if on_progress:
            on_progress(0, 0, "")
        return
    for idx, step in enumerate(actions, start=1):
        if on_progress:
            on_progress(idx, total, step.title)
        on_log(f"=== [{idx}/{total}] {step.title} ===")
        step.runner(dry_run, on_log)
