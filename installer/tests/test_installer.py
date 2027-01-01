"""Unit tests for the FeatheryOneOS installer wizard."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest

from installer.catalog import (
    SetupConfig,
    build_fsr_env_content,
    build_fsr_wrapper_script,
    build_input_lua,
    build_monitor_preset_conf,
    build_monitors_lua,
    needs_rpmfusion,
    resolve_distro_packages,
    resolve_dnf_packages,
)
from installer.debloat import (
    PROTECTED_PACKAGES,
    build_remove_old_packages_cmd,
    collect_preflight_report,
)
from installer.detect import (
    MonitorInfo,
    SystemProfile,
    _read_user_display_overrides,
    detect_default_browser,
    detect_input_preferences,
    detect_keyboard_preferences,
    parse_cpuinfo,
    parse_edid_max_refresh_hz,
    parse_edid_name,
    parse_hyprctl_monitors,
    parse_lspci_gpus,
    parse_os_release,
)
from installer.distro import (
    SUPPORTED_FAMILIES,
    build_install_commands,
    classify_os_release,
    load_packages_catalog,
)
from installer.dm import apply_login_session_root, detect_display_manager, upsert_ini_keys
from installer.executor import (
    _install_desktop_profile,
    _update_dualboot_toml,
    backup_existing_paths,
    build_plan,
    configure_login_session,
    execute_plan,
    is_valid_repo_dir,
    restore_backup,
)
from installer.i18n import STRINGS, Translator


class InstallerTests(unittest.TestCase):
    def test_i18n_parity_and_style(self) -> None:
        en_keys = set(STRINGS["en"].keys())
        pt_keys = set(STRINGS["pt_BR"].keys())
        self.assertEqual(en_keys, pt_keys, f"Mismatched keys: {en_keys ^ pt_keys}")
        for lang, table in STRINGS.items():
            for key, text in table.items():
                self.assertTrue(text.strip(), f"Empty translation for {lang}.{key}")
                self.assertNotIn("\u2014", text, f"Em-dash found in {lang}.{key}")
                self.assertNotIn("\u2013", text, f"En-dash found in {lang}.{key}")
        self.assertEqual(STRINGS["pt_BR"]["btn_apply"], "Aplicar Configuração")
        self.assertEqual(STRINGS["pt_BR"]["sum_log_header"], "Log de Execução")
        self.assertEqual(STRINGS["pt_BR"]["btn_next"], "Avançar")

    def test_translator_toggle(self) -> None:
        tr = Translator("en")
        self.assertEqual(tr.lang, "en")
        self.assertEqual(tr.t("lang_toggle_btn"), "PT-BR")
        tr.toggle()
        self.assertEqual(tr.lang, "pt_BR")
        self.assertEqual(tr.t("lang_toggle_btn"), "EN")
        tr.toggle()
        self.assertEqual(tr.lang, "en")

    def test_parse_os_release_nobara_vs_fedora_vs_other(self) -> None:
        nobara = 'NAME="Nobara Linux"\nID=nobara\nID_LIKE="fedora"\nVERSION_ID=44\n'
        self.assertEqual(parse_os_release(nobara)[0], "nobara")

        fedora = 'NAME="Fedora Linux"\nID=fedora\nVERSION_ID=44\n'
        self.assertEqual(parse_os_release(fedora)[0], "fedora")

        arch = 'NAME="Arch Linux"\nID=arch\n'
        self.assertEqual(parse_os_release(arch)[0], "other")

    def test_parse_cpu_and_gpus(self) -> None:
        cpu_txt = "vendor_id\t: AuthenticAMD\nmodel name\t: AMD Ryzen 7 7800X3D\n"
        model, vendor = parse_cpuinfo(cpu_txt)
        self.assertEqual(vendor, "amd")
        self.assertIn("7800X3D", model)

        hybrid_lspci = (
            "01:00.0 VGA compatible controller [0300]: NVIDIA Corporation AD106M [GeForce RTX 4070] [10de:2860]\n"
            "06:00.0 VGA compatible controller [0300]: Advanced Micro Devices, Inc. [AMD/ATI] Phoenix1 [1002:15bf]\n"
        )
        prof, names = parse_lspci_gpus(hybrid_lspci)
        self.assertEqual(prof, "hybrid")
        self.assertEqual(len(names), 2)

    def test_parse_hyprctl_monitors_and_edid(self) -> None:
        sample = """[
          {"name": "FALLBACK", "width": 1920, "height": 1080, "refreshRate": 60.0},
          {"name": "DP-1", "model": "27GP850", "width": 2560, "height": 1440, "refreshRate": 165.0, "vrr": true, "colorManagementPreset": "hdr"},
          {"name": "HDMI-A-1", "model": "Secondary", "width": 1920, "height": 1080, "refreshRate": 60.0, "vrr": false}
        ]"""
        mons = parse_hyprctl_monitors(sample)
        self.assertEqual(len(mons), 2)
        self.assertEqual(mons[0].model, "27GP850")
        self.assertEqual(mons[0].refresh_hz, 165)
        self.assertTrue(mons[0].vrr_capable)
        self.assertTrue(mons[0].hdr_capable)

        edid = bytearray(128)
        edid[54:59] = b"\x00\x00\x00\xfc\x00"
        edid[59:72] = b"DELL U2723QE\n"
        self.assertEqual(parse_edid_name(bytes(edid)), "DELL U2723QE")

    def test_nobara_vs_fedora_driver_packages(self) -> None:
        nobara_nv = SetupConfig(distro_id="nobara", gpu_profile="nvidia", install_gpu_drivers=True, install_vulkan32=True)
        self.assertFalse(needs_rpmfusion(nobara_nv))
        nobara_pkgs = resolve_dnf_packages(nobara_nv)
        self.assertIn("akmod-nvidia", nobara_pkgs)
        self.assertIn("nvidia-driver-cuda", nobara_pkgs)
        self.assertIn("nvidia-driver-libs.i686", nobara_pkgs)
        self.assertNotIn("xorg-x11-drv-nvidia-cuda", nobara_pkgs)

        fedora_nv = SetupConfig(distro_id="fedora", gpu_profile="nvidia", install_gpu_drivers=True, install_vulkan32=True)
        self.assertTrue(needs_rpmfusion(fedora_nv))
        fedora_pkgs = resolve_dnf_packages(fedora_nv)
        self.assertIn("akmod-nvidia", fedora_pkgs)
        self.assertIn("xorg-x11-drv-nvidia-cuda", fedora_pkgs)
        self.assertIn("xorg-x11-drv-nvidia-libs.i686", fedora_pkgs)

    def test_real_fsr_generation(self) -> None:
        env = build_fsr_env_content(3)
        self.assertIn("WINE_FULLSCREEN_FSR=1", env)
        self.assertIn("WINE_FULLSCREEN_FSR_STRENGTH=3", env)
        script = build_fsr_wrapper_script(2560, 1440, 165, 2, vrr=True, hdr=True)
        self.assertIn("gamescope -W", script)
        self.assertIn("-F fsr --fsr-sharpness", script)
        self.assertIn("--adaptive-sync", script)
        self.assertIn("--hdr-enabled", script)

    def test_dualboot_toml_update(self) -> None:
        orig = '[stream]\nenabled = true\n\n[dual_boot]\nwindows_mount = "/old"\nwindows_user = "Old"\n'
        updated = _update_dualboot_toml(orig, "/mnt/win", "Player", "/mnt/shared")
        self.assertIn('windows_mount = "/mnt/win"', updated)
        self.assertIn('windows_user = "Player"', updated)
        self.assertIn('hdd = "/mnt/shared"', updated)
        self.assertNotIn('"/old"', updated)
        self.assertIn("[stream]", updated)

    def test_dry_run_modifies_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            fake_repo = Path(tmp) / "repo"
            fake_repo.mkdir()
            prof = SystemProfile(
                distro_id="fedora",
                distro_name="Fedora Linux 44",
                fedora_version="44",
                root_fstype="btrfs",
                machine_type="desktop",
                gpu_profile="hybrid",
                monitors=[MonitorInfo("DP-1", "TestDisplay", 2560, 1440, 144, True, False)],
            )
            cfg = SetupConfig.from_profile(prof)
            cfg.enable_dualboot = True
            cfg.dry_run = True
            for lang in ("en", "pt_BR"):
                tr = Translator(lang)
                plan = build_plan(cfg, tr, fake_repo, home=fake_home)
                self.assertGreater(len(plan), 5)
                logs: list[str] = []
                execute_plan(plan, dry_run=True, on_log=logs.append)
                self.assertTrue(any("[DRY-RUN]" in line for line in logs))
                self.assertFalse(fake_home.exists(), "Dry-run must not create or touch files in HOME")

    def test_standalone_vs_local_repo_plan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            fake_home = base / "home"
            empty_dir = base / "downloads"
            empty_dir.mkdir()
            self.assertFalse(is_valid_repo_dir(empty_dir))

            cfg = SetupConfig(distro_id="nobara", install_desktop_tools=True)
            tr = Translator("en")
            standalone_plan = build_plan(cfg, tr, empty_dir, home=fake_home)
            self.assertIn("fetch_repo", [s.key for s in standalone_plan])

            local_repo = base / "repo"
            (local_repo / "desktop").mkdir(parents=True)
            (local_repo / "core").mkdir(parents=True)
            (local_repo / "install.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            self.assertTrue(is_valid_repo_dir(local_repo))

            repo_plan = build_plan(cfg, tr, local_repo, home=fake_home)
            self.assertNotIn("fetch_repo", [s.key for s in repo_plan])

    def test_classify_os_release_families(self) -> None:
        samples = [
            ('NAME="Nobara Linux"\nID=nobara\nID_LIKE="fedora"\nVERSION_ID=44\n', "fedora", "nobara", "dnf"),
            ('NAME="Fedora Linux"\nID=fedora\nVERSION_ID=44\n', "fedora", "fedora", "dnf"),
            ('NAME="Arch Linux"\nID=arch\n', "arch", "arch", "pacman"),
            ('NAME="CachyOS Linux"\nID=cachyos\nID_LIKE=arch\n', "arch", "cachyos", "pacman"),
            ('NAME="EndeavourOS"\nID=endeavouros\nID_LIKE=arch\n', "arch", "endeavouros", "pacman"),
            ('NAME="Debian GNU/Linux"\nID=debian\nVERSION_ID="13"\n', "debian", "debian", "apt"),
            ('NAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian\nVERSION_ID="26.04"\n', "debian", "ubuntu", "apt"),
            ('NAME="openSUSE Tumbleweed"\nID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n', "unsupported", "opensuse-tumbleweed", "none"),
        ]
        for text, exp_family, exp_id, exp_pm in samples:
            info = classify_os_release(text)
            self.assertEqual(info.family, exp_family, text)
            self.assertEqual(info.distro_id, exp_id, text)
            self.assertEqual(info.package_manager, exp_pm, text)

    def test_packages_catalog_covers_all_families(self) -> None:
        cat = load_packages_catalog()
        self.assertGreater(len(cat), 10)
        for logical, mapping in cat.items():
            for fam in SUPPORTED_FAMILIES:
                self.assertIn(fam, mapping, f"Logical package '{logical}' missing family '{fam}'")
                self.assertIsInstance(mapping[fam], list)

    def test_build_plan_dry_run_all_families(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local_repo = base / "repo"
            (local_repo / "desktop/profile").mkdir(parents=True)
            (local_repo / "core").mkdir(parents=True)
            (local_repo / "install.sh").write_text("#!/bin/sh\n", encoding="utf-8")

            cases = [
                ("fedora", "fedora", "44"),
                ("fedora", "nobara", "44"),
                ("arch", "arch", ""),
                ("debian", "debian", "13"),
                ("debian", "ubuntu", "26.04"),
            ]
            tr = Translator("en")
            for family, did, ver in cases:
                fake_home = base / f"home-{did}"
                prof = SystemProfile(
                    distro_family=family,
                    distro_id=did,
                    distro_name=did.title(),
                    fedora_version=ver,
                    root_fstype="ext4",
                    gpu_profile="amd",
                )
                cfg = SetupConfig.from_profile(prof)
                cfg.apply_profile("full")
                cfg.dry_run = True
                pkgs = resolve_distro_packages(cfg)
                self.assertTrue(pkgs, f"Expected packages for {did}")
                cmds = build_install_commands(family, pkgs)
                self.assertTrue(cmds)
                if family == "arch":
                    self.assertIn("-Syu", cmds[0], "Arch pacman must use -Syu to avoid partial upgrades")
                    self.assertNotIn("-Sy", cmds[0])
                plan = build_plan(cfg, tr, local_repo, home=fake_home)
                keys = [s.key for s in plan]
                self.assertIn("sys_pkgs", keys)
                self.assertIn("toolchain_check", keys)
                self.assertIn("stack_build", keys)
                self.assertIn("desktop_profile", keys)
                self.assertIn("login_session", keys)
                self.assertIn("game_monitor", keys)
                logs: list[str] = []
                execute_plan(plan, dry_run=True, on_log=logs.append)
                self.assertFalse(fake_home.exists(), f"Dry-run touched home for {did}")

            unsup = SystemProfile(distro_family="unsupported", distro_id="opensuse-tumbleweed", distro_name="openSUSE")
            cfg_u = SetupConfig.from_profile(unsup)
            self.assertEqual(build_plan(cfg_u, tr, local_repo, home=base / "home-u"), [])

    def test_backup_and_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            hypr_cfg = fake_home / ".config/hypr/hyprland.lua"
            hypr_cfg.parent.mkdir(parents=True)
            hypr_cfg.write_text("-- original user config\n", encoding="utf-8")

            logs: list[str] = []
            bdir = backup_existing_paths(
                fake_home,
                [".config/hypr/hyprland.lua"],
                dry_run=False,
                log=logs.append,
                stamp="20261230-120000",
            )
            self.assertIsNotNone(bdir)
            hypr_cfg.write_text("-- overwritten by setup\n", encoding="utf-8")

            ok, chosen, _ = restore_backup("20261230-120000", home=fake_home, log=logs.append)
            self.assertTrue(ok)
            self.assertEqual(chosen, bdir)
            self.assertEqual(hypr_cfg.read_text(encoding="utf-8"), "-- original user config\n")

    def test_monitor_preset_conf_connector_vs_model(self) -> None:
        cfg_same = SetupConfig(monitor_connector="eDP-1", monitor_model="eDP-1", monitor_res="1920x1200", monitor_hz=60)
        conf_same = build_monitor_preset_conf(cfg_same)
        self.assertIn("monitor = eDP-1, 1920x1200@60", conf_same)
        self.assertNotIn("desc:eDP-1", conf_same)

        cfg_model = SetupConfig(monitor_connector="DP-1", monitor_model="27GP850", monitor_res="2560x1440", monitor_hz=165, enable_vrr=True)
        conf_model = build_monitor_preset_conf(cfg_model)
        self.assertIn("monitor = desc:27GP850, 2560x1440@165", conf_model)
        self.assertIn("vrr = 1", conf_model)

    def test_login_session_configuration_all_dms(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            # 1. SDDM with existing plasma state.conf and stale [Autologin] Session=hyprland
            sddm_root = base / "sddm_root"
            sddm_home = base / "sddm_home"
            sddm_home.mkdir(parents=True)
            (sddm_root / "etc/systemd/system").mkdir(parents=True)
            (sddm_root / "etc/systemd/system/display-manager.service").symlink_to("/usr/lib/systemd/system/sddm.service")
            (sddm_root / "var/lib/sddm").mkdir(parents=True)
            (sddm_root / "var/lib/sddm/state.conf").write_text(
                "[Last]\nSession=/usr/share/wayland-sessions/plasma.desktop\nUser=alice\n",
                encoding="utf-8",
            )
            (sddm_root / "etc/sddm.conf").write_text("[Autologin]\nSession=hyprland\n", encoding="utf-8")
            self.assertEqual(detect_display_manager(sddm_root), "sddm")
            logs: list[str] = []
            configure_login_session(
                set_default=True,
                autologin=False,
                dry_run=False,
                log=logs.append,
                home_dir=sddm_home,
                root_prefix=sddm_root,
                username="alice",
                uid=1000,
            )
            state_txt = (sddm_root / "var/lib/sddm/state.conf").read_text(encoding="utf-8")
            self.assertIn("Session=/usr/share/wayland-sessions/featheryone.desktop", state_txt)
            self.assertIn("User=alice", state_txt)
            dropin_txt = (sddm_root / "etc/sddm.conf.d/60-featheryone.conf").read_text(encoding="utf-8")
            self.assertIn("Session=featheryone", dropin_txt)
            self.assertNotIn("User=", dropin_txt)
            self.assertIn("Session=featheryone", (sddm_home / ".dmrc").read_text(encoding="utf-8"))

            # Autologin enabled on SDDM
            apply_login_session_root(sddm_root, "alice", 1000, set_default=True, autologin=True)
            auto_txt = (sddm_root / "etc/sddm.conf.d/60-featheryone.conf").read_text(encoding="utf-8")
            self.assertIn("User=alice", auto_txt)
            self.assertIn("Session=featheryone", auto_txt)

            # 2. GDM / AccountsService
            gdm_root = base / "gdm_root"
            (gdm_root / "etc/systemd/system").mkdir(parents=True)
            (gdm_root / "etc/systemd/system/display-manager.service").symlink_to("/usr/lib/systemd/system/gdm.service")
            (gdm_root / "var/lib/AccountsService/users").mkdir(parents=True)
            (gdm_root / "var/lib/AccountsService/users/bob").write_text(
                "[User]\nSession=gnome\nXSession=gnome\nSystemAccount=false\n",
                encoding="utf-8",
            )
            (gdm_root / "etc/gdm").mkdir(parents=True)
            apply_login_session_root(gdm_root, "bob", 1000, set_default=True, autologin=True)
            acct_txt = (gdm_root / "var/lib/AccountsService/users/bob").read_text(encoding="utf-8")
            self.assertIn("Session=featheryone", acct_txt)
            self.assertIn("XSession=featheryone", acct_txt)
            gdm_cfg = (gdm_root / "etc/gdm/custom.conf").read_text(encoding="utf-8")
            self.assertIn("AutomaticLoginEnable=True", gdm_cfg)
            self.assertIn("AutomaticLogin=bob", gdm_cfg)

            # 3. LightDM
            ldm_root = base / "ldm_root"
            (ldm_root / "etc/systemd/system").mkdir(parents=True)
            (ldm_root / "etc/systemd/system/display-manager.service").symlink_to("/usr/lib/systemd/system/lightdm.service")
            apply_login_session_root(ldm_root, "carol", 1000, set_default=True, autologin=True)
            ldm_txt = (ldm_root / "etc/lightdm/lightdm.conf.d/60-featheryone.conf").read_text(encoding="utf-8")
            self.assertIn("user-session=featheryone", ldm_txt)
            self.assertIn("autologin-user=carol", ldm_txt)

            # 4. Plasma Login Manager
            plm_root = base / "plm_root"
            (plm_root / "etc/systemd/system").mkdir(parents=True)
            (plm_root / "etc/systemd/system/display-manager.service").symlink_to("/usr/lib/systemd/system/plasmalogin.service")
            apply_login_session_root(plm_root, "dana", 1000, set_default=True, autologin=True)
            self.assertIn(
                "Session=/usr/share/wayland-sessions/featheryone.desktop",
                (plm_root / "var/lib/plasmalogin/state.conf").read_text(encoding="utf-8"),
            )
            self.assertIn(
                "Session=featheryone.desktop",
                (plm_root / "etc/plasmalogin.conf.d/60-featheryone.conf").read_text(encoding="utf-8"),
            )

    def test_desktop_profile_wallpaper_fallback_and_unit_guards(self) -> None:
        repo_root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            wants = fake_home / ".config/systemd/user/graphical-session.target.wants"
            wants.mkdir(parents=True)
            (wants / "noctalia-shell.service").symlink_to("../noctalia-shell.service")
            (wants / "wallpaperengine.service").symlink_to("../wallpaperengine.service")

            cfg = SetupConfig(distro_family="arch", distro_id="cachyos")
            cfg.apply_profile("full")
            logs: list[str] = []
            _install_desktop_profile(cfg, repo_root, fake_home, False, logs.append)

            shell_json = json.loads((fake_home / ".config/caelestia/shell.json").read_text(encoding="utf-8"))
            self.assertTrue(shell_json["background"]["enabled"])
            self.assertTrue(shell_json["background"]["wallpaperEnabled"])

            noctalia_dropin = fake_home / ".config/systemd/user/noctalia-shell.service.d/featheryone-exclude.conf"
            we_dropin = fake_home / ".config/systemd/user/wallpaperengine.service.d/featheryone-exclude.conf"
            self.assertTrue(noctalia_dropin.is_file())
            self.assertTrue(we_dropin.is_file())
            self.assertIn("ConditionEnvironment=!FEATHERYONE_SESSION=1", noctalia_dropin.read_text(encoding="utf-8"))

            wp_state = fake_home / ".local/state/caelestia/wallpaper/path.txt"
            self.assertTrue(wp_state.is_file())

    def test_upsert_ini_keys_preserves_comments(self) -> None:
        raw = "# Header comment\n[Last]\n# keep me\nSession=old\nUser=alice\n\n[Other]\nKey=Val\n"
        out = upsert_ini_keys(raw, "Last", {"Session": "new", "Extra": "1"})
        self.assertIn("# Header comment", out)
        self.assertIn("# keep me", out)
        self.assertIn("Session=new", out)
        self.assertIn("Extra=1", out)
        self.assertIn("[Other]\nKey=Val", out)

    def test_preference_migration_and_edid_refresh(self) -> None:
        # Build a 128-byte EDID with a 2560x1440 @ 165 Hz DTD at offset 54:
        # h_active=2560 (0xa00), h_blank=160 (0x0a0) -> h_total=2720
        # v_active=1440 (0x5a0), v_blank=46 (0x02e) -> v_total=1486
        # pixel_clock = 2720 * 1486 * 165 / 10000 = 66692 (0x10484 -> capped 16-bit: use 1920x1080@144Hz: 2080*1111*144/10000 = 33276)
        edid = bytearray(128)
        pclk = 33276
        edid[54] = pclk & 0xFF
        edid[55] = (pclk >> 8) & 0xFF
        edid[56] = 1920 & 0xFF
        edid[57] = 160 & 0xFF
        edid[58] = (((1920 >> 8) & 0x0F) << 4) | ((160 >> 8) & 0x0F)
        edid[59] = 1080 & 0xFF
        edid[60] = 31 & 0xFF
        edid[61] = (((1080 >> 8) & 0x0F) << 4) | ((31 >> 8) & 0x0F)
        self.assertEqual(parse_edid_max_refresh_hz(bytes(edid), 1920, 1080), 144)

        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp)
            (fake_home / ".config").mkdir()
            (fake_home / ".config/kxkbrc").write_text("[Layout]\nLayoutList=br,us\nVariantList=,intl\n", encoding="utf-8")
            (fake_home / ".config/kcminputrc").write_text("NaturalScroll=false\nTapToClick=true\nNumLock=0\n", encoding="utf-8")
            (fake_home / ".config/mimeapps.list").write_text("[Default Applications]\nx-scheme-handler/https=firefox.desktop\n", encoding="utf-8")
            (fake_home / ".local/share/kscreen").mkdir(parents=True)
            (fake_home / ".local/share/kscreen/out1").write_text(
                '[{"enabled": true, "metadata": {"name": "eDP-1"}, "mode": {"refresh": 165.0}, "scale": 1.25}]',
                encoding="utf-8",
            )

            old_env = os.environ.pop("XKB_DEFAULT_LAYOUT", None)
            try:
                lay, var = detect_keyboard_preferences(home_dir=fake_home)
            finally:
                if old_env is not None:
                    os.environ["XKB_DEFAULT_LAYOUT"] = old_env
            self.assertEqual(lay, "br")
            self.assertEqual(var, "")
            nat, tap, nl = detect_input_preferences(home_dir=fake_home)
            self.assertFalse(nat)
            self.assertTrue(tap)
            self.assertTrue(nl)
            self.assertEqual(detect_default_browser(home_dir=fake_home), "firefox")
            ovrs = _read_user_display_overrides(home_dir=fake_home)
            self.assertEqual(ovrs["eDP-1"], (165, 1.25))

        lua_in = build_input_lua("br", "abnt2", natural_scroll=False, tap_to_click=True, numlock_by_default=True)
        self.assertIn('kb_layout = "br"', lua_in)
        self.assertIn('kb_variant = "abnt2"', lua_in)
        self.assertIn("natural_scroll = false", lua_in)
        self.assertIn("tap_to_click = true", lua_in)

        cfg = SetupConfig(monitor_connector="eDP-1", monitor_res="2560x1600", monitor_hz=165, monitor_scale=1.5)
        self.assertIn("MON_MAIN_SCALE = 1.5", build_monitors_lua(cfg))

    def test_preflight_validations_and_protected_removals(self) -> None:
        tr = Translator("pt_BR")
        prof = SystemProfile(distro_family="arch", distro_id="arch", distro_name="Arch Linux")

        bad_cfg = SetupConfig.from_profile(prof)
        bad_cfg.monitor_scale = 9.0
        bad_cfg.kb_layout = "123!!"
        bad_cfg.enable_dualboot = True
        bad_cfg.dualboot_win_mount = "relative/path"
        errs, _ = collect_preflight_report(bad_cfg, prof, tr, check_live_resources=False)
        self.assertGreaterEqual(len(errs), 3)

        good_cfg = SetupConfig.from_profile(prof)
        errs_ok, _ = collect_preflight_report(good_cfg, prof, tr, check_live_resources=False)
        self.assertEqual(errs_ok, [])

        # Protected packages must never appear in removal commands
        mixed = ["plasma-desktop", "sddm", "breeze", "polkit-kde-agent", "networkmanager", "noctalia-shell"]
        for fam in ("arch", "fedora", "debian"):
            cmd = build_remove_old_packages_cmd(fam, mixed)
            for prot in PROTECTED_PACKAGES:
                self.assertNotIn(prot, cmd)
            self.assertIn("plasma-desktop", cmd)
            self.assertIn("noctalia-shell", cmd)

    def test_feathery_autostart_filtering(self) -> None:
        import importlib.machinery
        import importlib.util

        repo_root = Path(__file__).resolve().parents[2]
        script_path = repo_root / "desktop/profile/bin/feathery-autostart"
        loader = importlib.machinery.SourceFileLoader("feathery_autostart_mod", str(script_path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec is not None
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)

        self.assertTrue(mod._should_skip(Path("org.kde.discover.notifier.desktop"), {"Exec": "/usr/lib/discoverNotifier"}))
        self.assertTrue(mod._should_skip(Path("baloo_file.desktop"), {"Exec": "baloo_file"}))
        self.assertTrue(mod._should_skip(Path("kde-only.desktop"), {"Exec": "foo", "OnlyShowIn": "KDE;"}))
        self.assertFalse(mod._should_skip(Path("dev.deedles.Trayscale.desktop"), {"Exec": "/usr/bin/flatpak run dev.deedles.Trayscale"}))
        self.assertEqual(mod._clean_exec("uwsm app -- com.rtosta.zapzap %U"), ["com.rtosta.zapzap"])

    def test_sanitization_and_style_audit(self) -> None:
        import re

        repo_root = Path(__file__).resolve().parents[2]
        scan_roots = [
            repo_root / "desktop/profile",
            repo_root / "installer",
            repo_root / "build/build.py",
            repo_root / "build/versions.lock",
            repo_root / "README.md",
            repo_root / "THIRD_PARTY_NOTICES.md",
        ]
        wiki_dir = repo_root.parent / "FeatheryOneOS.wiki"
        if wiki_dir.is_dir():
            scan_roots.append(wiki_dir)
        # Build regexes without embedding literal personal strings in source comments
        forbidden_re = re.compile(
            r"("
            + "|".join(
                [
                    r"civilian" + r"_bird",
                    r"\bbird" + r"one\b",
                    r"\bca" + r"chy\b",
                    r"\bvana" + r"heim\b",
                    r"\brip" + r"tide\b",
                    r"\bholi" + r"day\b",
                    r"Millennium" + r"Falcon",
                    r"1002:" + r"73ef",
                    r"Co-Authored-" + r"By",
                    r"Generated with " + r"AI",
                    r"/home/[a-zA-Z0-9_-]+/",
                    "\u2014",
                    "\u2013",
                ]
            )
            + r")",
            re.IGNORECASE,
        )
        self_file = Path(__file__).resolve()
        hits: list[str] = []
        for root in scan_roots:
            files = [root] if root.is_file() else [p for p in root.rglob("*") if p.is_file()]
            for p in files:
                if p.resolve() == self_file:
                    continue
                if p.suffix.lower() in (".png", ".jpg", ".svg", ".lock", ".pyc"):
                    continue
                if "__pycache__" in p.parts:
                    continue
                text = p.read_text(encoding="utf-8", errors="ignore")
                for m in forbidden_re.finditer(text):
                    line_no = text.count("\n", 0, m.start()) + 1
                    hits.append(f"{p.relative_to(repo_root)}:{line_no}: {m.group(0)!r}")
        self.assertEqual(hits, [], "Sanitization audit failed:\n" + "\n".join(hits[:20]))


if __name__ == "__main__":
    unittest.main()
