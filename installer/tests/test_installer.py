"""Unit tests for the FeatheryOneOS installer wizard."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from installer.catalog import (
    SetupConfig,
    build_fsr_env_content,
    build_fsr_wrapper_script,
    needs_rpmfusion,
    resolve_distro_packages,
    resolve_dnf_packages,
)
from installer.detect import (
    MonitorInfo,
    SystemProfile,
    parse_cpuinfo,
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
from installer.executor import (
    _update_dualboot_toml,
    backup_existing_paths,
    build_plan,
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
