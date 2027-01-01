"""Interactive and non-interactive terminal wizard (SSH/TTY or --cli)."""
from __future__ import annotations

from pathlib import Path
import sys

from installer.catalog import SetupConfig
from installer.debloat import collect_preflight_report, detect_removable_old_packages
from installer.detect import SystemProfile, detect_system
from installer.distro import SUPPORTED_FAMILIES
from installer.executor import build_plan, execute_plan, trigger_logout, trigger_reboot
from installer.i18n import Translator


def _ask(prompt: str, default: str, tr: Translator) -> str:
    while True:
        try:
            raw = input(f"{prompt} [{default}]: ").strip()
        except EOFError:
            return default
        if raw.lower() == "lang":
            tr.toggle()
            print(f"-> {tr.t('lang_current')}")
            continue
        return raw if raw else default


def _ask_bool(prompt: str, default: bool, tr: Translator) -> bool:
    yes_tok = "s" if tr.lang == "pt_BR" else "y"
    no_tok = "n"
    def_str = yes_tok if default else no_tok
    while True:
        try:
            raw = input(f"{prompt} {tr.t('cli_yes_no')} [{def_str}]: ").strip().lower()
        except EOFError:
            return default
        if raw == "lang":
            tr.toggle()
            print(f"-> {tr.t('lang_current')}")
            continue
        if not raw:
            return default
        if raw in ("y", "yes", "s", "sim", "1", "true"):
            return True
        if raw in ("n", "no", "nao", "0", "false"):
            return False


def _ask_choice(prompt: str, options: list[tuple[str, str]], current: str, tr: Translator) -> str:
    keys = [k for k, _ in options]
    default_idx = keys.index(current) + 1 if current in keys else 1
    while True:
        print(f"\n{prompt}:")
        for idx, (_, label_key) in enumerate(options, start=1):
            mark = "*" if idx == default_idx else " "
            print(f"  {mark} {idx}) {tr.t(label_key)}")
        try:
            raw = input(f"Choice [1-{len(options)}, default {default_idx}]: ").strip().lower()
        except EOFError:
            return options[default_idx - 1][0]
        if raw == "lang":
            tr.toggle()
            print(f"-> {tr.t('lang_current')}")
            continue
        if not raw:
            return options[default_idx - 1][0]
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1][0]


def format_distro_summary(profile: SystemProfile, tr: Translator) -> str:
    if profile.distro_id == "nobara":
        return tr.t("hw_distro_nobara")
    if profile.distro_id == "fedora" or profile.distro_family == "fedora":
        return tr.t("hw_distro_fedora")
    if profile.distro_family == "arch":
        return tr.t("hw_distro_arch", name=profile.distro_name)
    if profile.distro_family == "debian":
        return tr.t("hw_distro_debian", name=profile.distro_name)
    return tr.t("hw_distro_other", name=profile.distro_name)


def run_cli_wizard(
    repo_dir: Path,
    *,
    lang: str = "en",
    force_dry_run: bool = False,
    non_interactive: bool = False,
    profile_preset: str | None = None,
) -> int:
    tr = Translator(lang)
    profile = detect_system()
    cfg = SetupConfig.from_profile(profile)
    if profile_preset:
        cfg.apply_profile(profile_preset)
    if force_dry_run:
        cfg.dry_run = True

    print(tr.t("cli_banner"))
    print(f"{tr.t('lang_current')}")
    print(f"{tr.t('hw_distro_label')}: {format_distro_summary(profile, tr)}")
    print(f"{tr.t('hw_root_fs')}: {profile.root_fstype}")
    print(f"{tr.t('hw_cpu_label')}: {profile.cpu_model}")
    if profile.gpu_names:
        print(f"{tr.t('hw_gpu_detected')}: {', '.join(profile.gpu_names)}")
    if profile.monitors:
        print(f"{tr.t('hw_mon_detected_list')}: {'; '.join(m.summary() for m in profile.monitors)}")
    else:
        print(tr.t("hw_mon_none"))

    if cfg.effective_family() not in SUPPORTED_FAMILIES:
        print(f"\nERROR: {tr.t('err_unsupported_distro', name=profile.distro_name)}", file=sys.stderr)
        return 2

    if not non_interactive:
        print(f"\n{tr.t('cli_lang_hint')}")
        print(f"\n--- {tr.t('step_1_title')} ---")
        cfg.machine_type = _ask_choice(
            tr.t("hw_machine_label"),
            [("desktop", "hw_machine_desktop"), ("laptop", "hw_machine_laptop")],
            cfg.machine_type,
            tr,
        )
        cfg.gpu_profile = _ask_choice(
            tr.t("hw_gpu_label"),
            [
                ("amd", "hw_gpu_amd"),
                ("nvidia", "hw_gpu_nvidia"),
                ("intel", "hw_gpu_intel"),
                ("hybrid", "hw_gpu_hybrid"),
            ],
            cfg.gpu_profile,
            tr,
        )
        cfg.monitor_model = _ask(tr.t("hw_mon_model"), cfg.monitor_model or "Generic", tr)
        while True:
            cfg.monitor_res = _ask(tr.t("hw_mon_res"), cfg.monitor_res, tr)
            try:
                cfg.parse_resolution()
                break
            except ValueError:
                print(tr.t("err_invalid_res", val=cfg.monitor_res))
        while True:
            hz_raw = _ask(tr.t("hw_mon_hz"), str(cfg.monitor_hz), tr)
            if hz_raw.isdigit() and 24 <= int(hz_raw) <= 600:
                cfg.monitor_hz = int(hz_raw)
                break
            print(tr.t("err_invalid_hz", val=hz_raw))
        while True:
            scale_raw = _ask(tr.t("hw_mon_scale"), f"{cfg.monitor_scale:g}", tr)
            try:
                cfg.monitor_scale = float(scale_raw)
                cfg.parse_scale()
                break
            except ValueError:
                print(tr.t("err_invalid_scale", val=scale_raw))
        cfg.enable_vrr = _ask_bool(tr.t("hw_mon_vrr"), cfg.enable_vrr, tr)
        cfg.enable_hdr = _ask_bool(tr.t("hw_mon_hdr"), cfg.enable_hdr, tr)
        cfg.kb_layout = _ask(tr.t("hw_kb_layout"), cfg.kb_layout, tr)
        cfg.kb_variant = _ask(tr.t("hw_kb_variant"), cfg.kb_variant, tr)
        cfg.touchpad_natural_scroll = _ask_bool(tr.t("hw_tp_natural"), cfg.touchpad_natural_scroll, tr)
        cfg.touchpad_tap_to_click = _ask_bool(tr.t("hw_tp_tap"), cfg.touchpad_tap_to_click, tr)

        print(f"\n--- {tr.t('step_2_title')} ---")
        cfg.install_gpu_drivers = _ask_bool(tr.t("drv_install_gpu"), cfg.install_gpu_drivers, tr)
        cfg.install_vulkan32 = _ask_bool(tr.t("drv_vulkan32"), cfg.install_vulkan32, tr)
        cfg.enable_fsr = _ask_bool(tr.t("drv_fsr"), cfg.enable_fsr, tr)
        if cfg.enable_fsr:
            sharp_raw = _ask(tr.t("drv_fsr_sharpness"), str(cfg.fsr_sharpness), tr)
            if sharp_raw.isdigit():
                cfg.fsr_sharpness = max(0, min(5, int(sharp_raw)))
        cfg.install_gamescope = _ask_bool(tr.t("drv_gamescope"), cfg.install_gamescope, tr)
        cfg.install_gamemode = _ask_bool(tr.t("drv_gamemode"), cfg.install_gamemode, tr)
        cfg.install_mangohud = _ask_bool(tr.t("drv_mangohud"), cfg.install_mangohud, tr)
        cfg.install_gaming_utils = _ask_bool(tr.t("drv_gaming_utils"), cfg.install_gaming_utils, tr)

        print(f"\n--- {tr.t('step_3_title')} ---")
        cfg.install_hyprland_stack = _ask_bool(tr.t("desk_hyprland"), cfg.install_hyprland_stack, tr)
        cfg.install_caelestia_shell = _ask_bool(tr.t("desk_caelestia"), cfg.install_caelestia_shell, tr)
        cfg.install_waywallen = _ask_bool(tr.t("desk_waywallen"), cfg.install_waywallen, tr)
        cfg.install_kitty_config = _ask_bool(tr.t("desk_kitty"), cfg.install_kitty_config, tr)
        cfg.install_app_theme_sync = _ask_bool(tr.t("desk_app_sync"), cfg.install_app_theme_sync, tr)
        cfg.install_desktop_scripts = _ask_bool(tr.t("desk_scripts"), cfg.install_desktop_scripts, tr)
        cfg.install_default_wallpaper = _ask_bool(tr.t("desk_wallpaper"), cfg.install_default_wallpaper, tr)
        cfg.set_default_session = _ask_bool(tr.t("desk_default_session"), cfg.set_default_session, tr)
        cfg.enable_autologin = _ask_bool(tr.t("desk_autologin"), cfg.enable_autologin, tr)

        print(f"\n--- {tr.t('step_4_title')} ---")
        cfg.install_desktop_tools = _ask_bool(tr.t("pref_mod_desktop"), cfg.install_desktop_tools, tr)
        if cfg.root_fstype != "btrfs" or cfg.effective_family() != "fedora":
            print(f"  (!) {tr.t('pref_mod_snapshots_warn')}")
        cfg.install_snapshots = _ask_bool(tr.t("pref_mod_snapshots"), cfg.install_snapshots, tr)
        cfg.install_game_monitor = _ask_bool(tr.t("pref_mod_gamemon"), cfg.install_game_monitor, tr)
        cfg.install_core_shadow = _ask_bool(tr.t("pref_mod_core"), cfg.install_core_shadow, tr)

        cfg.browser = _ask_choice(
            tr.t("pref_browser_label"),
            [
                ("none", "pref_browser_none"),
                ("firefox", "pref_browser_firefox"),
                ("chromium", "pref_browser_chromium"),
                ("brave", "pref_browser_brave"),
            ],
            cfg.browser,
            tr,
        )
        cfg.install_extra_cli = _ask_bool(tr.t("pref_opt_pkgs"), cfg.install_extra_cli, tr)
        cfg.power_profile = _ask_choice(
            tr.t("pref_power_label"),
            [
                ("keep", "pref_power_keep"),
                ("performance", "pref_power_performance"),
                ("balanced", "pref_power_balanced"),
                ("powersave", "pref_power_powersave"),
            ],
            cfg.power_profile,
            tr,
        )
        cfg.theme_preset = _ask_choice(
            tr.t("pref_theme_preset"),
            [("default", "pref_theme_default"), ("vivid", "pref_theme_vivid")],
            cfg.theme_preset,
            tr,
        )
        cfg.enable_liquid_glass = _ask_bool(tr.t("pref_glass"), cfg.enable_liquid_glass, tr)
        cfg.create_starter_configs = _ask_bool(tr.t("pref_init_configs"), cfg.create_starter_configs, tr)
        cfg.isolate_old_desktop = _ask_bool(tr.t("pref_isolate_old"), cfg.isolate_old_desktop, tr)
        cfg.preserve_user_autostart = _ask_bool(tr.t("pref_preserve_autostart"), cfg.preserve_user_autostart, tr)
        cfg.optimize_power_daemon = _ask_bool(tr.t("pref_optimize_power"), cfg.optimize_power_daemon, tr)
        _, old_pkgs = detect_removable_old_packages(cfg.effective_family())
        if old_pkgs:
            preview = ", ".join(old_pkgs[:10]) + (f" (+{len(old_pkgs) - 10})" if len(old_pkgs) > 10 else "")
            cfg.remove_old_desktop_pkgs = _ask_bool(tr.t("pref_remove_old_pkgs"), cfg.remove_old_desktop_pkgs, tr)
            if cfg.remove_old_desktop_pkgs:
                print(f"  (!) {tr.t('pref_remove_old_pkgs_warn', count=len(old_pkgs), pkgs=preview)}")
                confirm_raw = input(f"  {tr.t('cli_confirm_remove_old', count=len(old_pkgs))}: ").strip().lower()
                if confirm_raw not in ("yes", "sim"):
                    cfg.remove_old_desktop_pkgs = False
        cfg.enable_dualboot = _ask_bool(tr.t("pref_dualboot_enable"), cfg.enable_dualboot, tr)
        if cfg.enable_dualboot:
            cfg.dualboot_win_mount = _ask(tr.t("pref_dualboot_win_mount"), cfg.dualboot_win_mount, tr)
            cfg.dualboot_win_user = _ask(tr.t("pref_dualboot_win_user"), cfg.dualboot_win_user, tr)
            cfg.dualboot_hdd = _ask(tr.t("pref_dualboot_hdd"), cfg.dualboot_hdd, tr)

    while True:
        errs, warns = collect_preflight_report(cfg, profile, tr)
        plan = build_plan(cfg, tr, repo_dir)
        print(f"\n--- {tr.t('step_5_title')} ---")
        print(f"{tr.t('sum_preflight_header')}:")
        for e in errs:
            print(f"  [ERROR] {e}")
        for w in warns:
            print(f"  - {w}")
        if errs:
            return 2
        print(f"\n{tr.t('sum_plan_header')} ({'DRY-RUN' if cfg.dry_run else 'LIVE'}):")
        if not plan:
            print(f"  - {tr.t('sum_plan_nothing')}")
        for idx, act in enumerate(plan, start=1):
            print(f"  {idx}. {act.title}")
            print(f"     -> {act.preview}")

        if non_interactive:
            break

        try:
            ans = input(f"\n{tr.t('cli_confirm_apply')}: ").strip().lower()
        except EOFError:
            print(tr.t("cli_aborted"))
            return 1
        if ans in ("l", "lang"):
            tr.toggle()
            continue
        if ans == "d":
            cfg.dry_run = True
            break
        if ans in ("y", "yes", "s", "sim"):
            break
        print(tr.t("cli_aborted"))
        return 0

    def _on_progress(idx: int, total: int, title: str) -> None:
        if total > 0:
            pct = int((idx - 1) * 100 / total)
            print(f"[{pct:3d}%] {tr.t('sum_status_running', idx=idx, total=total, title=title)}", flush=True)

    try:
        execute_plan(plan, dry_run=cfg.dry_run, on_log=lambda line: print(f"  {line}", flush=True), on_progress=_on_progress)
    except Exception as exc:
        print(tr.t("sum_status_failed", idx="?", total=len(plan), error=str(exc)), file=sys.stderr)
        return 1

    done_key = "sum_status_done_dry" if cfg.dry_run else ("sum_status_done_default" if cfg.set_default_session else "sum_status_done_real")
    print("[100%] " + tr.t(done_key))
    if not cfg.dry_run and not non_interactive:
        try:
            next_act = input(f"\n{tr.t('cli_prompt_next_action')}: ").strip().lower()
        except EOFError:
            next_act = ""
        if next_act == "r":
            ok_act, err = trigger_reboot()
            if not ok_act:
                print(tr.t("err_power_action", action=tr.t("btn_reboot_now"), error=err), file=sys.stderr)
        elif next_act == "l":
            ok_act, err = trigger_logout()
            if not ok_act:
                print(tr.t("err_power_action", action=tr.t("btn_logout_now"), error=err), file=sys.stderr)
    return 0
