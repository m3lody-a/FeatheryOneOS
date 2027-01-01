"""GTK 4 graphical wizard for FeatheryOneOS with real-time EN / PT-BR switching."""
from __future__ import annotations

from pathlib import Path
import threading
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from installer.catalog import SetupConfig  # noqa: E402
from installer.cli import format_distro_summary  # noqa: E402
from installer.debloat import collect_preflight_report, detect_removable_old_packages  # noqa: E402
from installer.detect import SystemProfile, detect_system  # noqa: E402
from installer.distro import SUPPORTED_FAMILIES  # noqa: E402
from installer.executor import (  # noqa: E402
    StepAction,
    build_plan,
    execute_plan,
    trigger_logout,
    trigger_reboot,
)
from installer.i18n import Translator  # noqa: E402


CSS = b"""
.step-header {
    font-size: 16pt;
    font-weight: 700;
}
.section-title {
    font-size: 11pt;
    font-weight: 700;
    margin-top: 8px;
}
.dim-note {
    opacity: 0.78;
    font-size: 9.5pt;
}
.lang-btn {
    font-weight: 700;
    padding-left: 14px;
    padding-right: 14px;
}
.mono-box {
    font-family: monospace;
    font-size: 9.5pt;
}
.error-banner {
    color: #e05252;
    font-weight: 600;
}
"""

TOTAL_STEPS = 5
LAST_STEP = TOTAL_STEPS - 1


class WizardWindow(Gtk.ApplicationWindow):
    def __init__(
        self,
        app: Gtk.Application,
        repo_dir: Path,
        tr: Translator,
        *,
        initial_dry_run: bool = False,
    ) -> None:
        super().__init__(application=app)
        self.repo_dir = repo_dir
        self.tr = tr
        self.profile: SystemProfile = detect_system()
        self.cfg: SetupConfig = SetupConfig.from_profile(self.profile)
        if initial_dry_run:
            self.cfg.dry_run = True

        self._i18n_hooks: list[Callable[[], None]] = []
        self._step_index = 0
        self._running = False
        self._current_plan: list[StepAction] = []
        self._has_blocking_errors = False
        self._log_end_mark: Gtk.TextMark | None = None
        self._status_key = "sum_status_ready"
        self._status_kwargs: dict[str, object] = {}

        self.set_default_size(900, 680)
        self.connect("close-request", self._on_close_request)
        self._install_css()
        self._build_ui()
        self._populate_from_config()
        self._refresh_translations()
        self._update_step_nav()

    def _is_supported_distro(self) -> bool:
        return self.cfg.effective_family() in SUPPORTED_FAMILIES

    def _install_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        display = self.get_display()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

    def _bind_text(self, setter: Callable[[str], None], key: str) -> None:
        self._i18n_hooks.append(lambda: setter(self.tr.t(key)))

    def _make_section_label(self, key: str) -> Gtk.Label:
        lbl = Gtk.Label(xalign=0.0)
        lbl.add_css_class("section-title")
        self._bind_text(lbl.set_text, key)
        return lbl

    def _make_note_label(self, key: str) -> Gtk.Label:
        lbl = Gtk.Label(xalign=0.0, wrap=True)
        lbl.add_css_class("dim-note")
        self._bind_text(lbl.set_text, key)
        return lbl

    def _make_check(self, key: str, desc_key: str | None = None) -> tuple[Gtk.Box, Gtk.CheckButton]:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        chk = Gtk.CheckButton()
        self._bind_text(chk.set_label, key)
        box.append(chk)
        if desc_key:
            note = self._make_note_label(desc_key)
            note.set_margin_start(26)
            box.append(note)
        return box, chk

    def _make_dropdown(self, items: list[tuple[str, str]]) -> tuple[Gtk.DropDown, list[str]]:
        codes = [code for code, _ in items]
        label_keys = [lkey for _, lkey in items]
        model = Gtk.StringList.new([self.tr.t(k) for k in label_keys])
        dd = Gtk.DropDown(model=model)

        def _retranslate_dd() -> None:
            sel = dd.get_selected()
            new_model = Gtk.StringList.new([self.tr.t(k) for k in label_keys])
            dd.set_model(new_model)
            if sel != Gtk.INVALID_LIST_POSITION and sel < len(codes):
                dd.set_selected(sel)

        self._i18n_hooks.append(_retranslate_dd)
        return dd, codes

    def _labeled_row(self, label_key: str, widget: Gtk.Widget) -> Gtk.Box:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        lbl = Gtk.Label(xalign=0.0)
        lbl.set_size_request(250, -1)
        self._bind_text(lbl.set_text, label_key)
        widget.set_hexpand(True)
        row.append(lbl)
        row.append(widget)
        return row

    def _build_ui(self) -> None:
        header = Gtk.HeaderBar()
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.header_title = Gtk.Label(xalign=0.0)
        self.header_title.add_css_class("title")
        self.header_sub = Gtk.Label(xalign=0.0)
        self.header_sub.add_css_class("subtitle")
        title_box.append(self.header_title)
        title_box.append(self.header_sub)
        header.set_title_widget(title_box)
        self._bind_text(self.header_title.set_text, "app_title")
        self._bind_text(self.header_sub.set_text, "app_subtitle")

        self.lang_btn = Gtk.Button()
        self.lang_btn.add_css_class("suggested-action")
        self.lang_btn.add_css_class("lang-btn")
        self.lang_btn.connect("clicked", self._on_toggle_lang)
        header.pack_end(self.lang_btn)
        self.set_titlebar(header)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.set_child(root)

        step_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        step_bar.set_margin_top(12)
        step_bar.set_margin_bottom(8)
        step_bar.set_margin_start(18)
        step_bar.set_margin_end(18)
        self.step_labels: list[Gtk.Label] = []
        for idx in range(1, TOTAL_STEPS + 1):
            sl = Gtk.Label(xalign=0.0)
            sl.set_hexpand(True)
            self._bind_text(sl.set_text, f"step_{idx}_title")
            step_bar.append(sl)
            self.step_labels.append(sl)
        root.append(step_bar)
        root.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        self.unsupported_banner = Gtk.Label(xalign=0.0, wrap=True)
        self.unsupported_banner.add_css_class("error-banner")
        self.unsupported_banner.set_margin_start(18)
        self.unsupported_banner.set_margin_end(18)
        self.unsupported_banner.set_margin_top(6)
        self.unsupported_banner.set_visible(False)
        root.append(self.unsupported_banner)

        self.error_label = Gtk.Label(xalign=0.0, wrap=True)
        self.error_label.add_css_class("error-banner")
        self.error_label.set_margin_start(18)
        self.error_label.set_margin_end(18)
        self.error_label.set_margin_top(6)
        self.error_label.set_visible(False)
        root.append(self.error_label)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_vexpand(True)
        self.stack.add_named(self._build_step1(), "step0")
        self.stack.add_named(self._build_step2(), "step1")
        self.stack.add_named(self._build_step3_desktop(), "step2")
        self.stack.add_named(self._build_step4_prefs(), "step3")
        self.stack.add_named(self._build_step5_summary(), "step4")
        root.append(self.stack)

        root.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        nav.set_margin_top(12)
        nav.set_margin_bottom(12)
        nav.set_margin_start(18)
        nav.set_margin_end(18)

        self.close_btn = Gtk.Button()
        self._bind_text(self.close_btn.set_label, "btn_cancel")
        self.close_btn.connect("clicked", lambda *_: self.close())
        nav.append(self.close_btn)

        self.redetect_btn = Gtk.Button()
        self._bind_text(self.redetect_btn.set_label, "btn_redetect")
        self.redetect_btn.connect("clicked", self._on_redetect)
        nav.append(self.redetect_btn)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        nav.append(spacer)

        self.back_btn = Gtk.Button()
        self._bind_text(self.back_btn.set_label, "btn_back")
        self.back_btn.connect("clicked", self._on_back)
        nav.append(self.back_btn)

        self.next_btn = Gtk.Button()
        self.next_btn.add_css_class("suggested-action")
        self._bind_text(self.next_btn.set_label, "btn_next")
        self.next_btn.connect("clicked", self._on_next)
        nav.append(self.next_btn)

        self.apply_btn = Gtk.Button()
        self.apply_btn.add_css_class("suggested-action")
        self.apply_btn.connect("clicked", self._on_apply)
        nav.append(self.apply_btn)

        root.append(nav)

    def _scrolled_page(self) -> tuple[Gtk.ScrolledWindow, Gtk.Box]:
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(14)
        box.set_margin_bottom(14)
        box.set_margin_start(18)
        box.set_margin_end(18)
        sw.set_child(box)
        return sw, box

    def _build_step1(self) -> Gtk.Widget:
        sw, box = self._scrolled_page()
        hdr = Gtk.Label(xalign=0.0)
        hdr.add_css_class("step-header")
        self._bind_text(hdr.set_text, "step_1_title")
        box.append(hdr)
        box.append(self._make_note_label("hw_intro"))

        self.distro_value_lbl = Gtk.Label(xalign=0.0, wrap=True)
        box.append(self._labeled_row("hw_distro_label", self.distro_value_lbl))

        self.rootfs_value_lbl = Gtk.Label(xalign=0.0)
        box.append(self._labeled_row("hw_root_fs", self.rootfs_value_lbl))

        self.cpu_entry = Gtk.Entry()
        box.append(self._labeled_row("hw_cpu_label", self.cpu_entry))

        self.machine_dd, self.machine_codes = self._make_dropdown(
            [("desktop", "hw_machine_desktop"), ("laptop", "hw_machine_laptop")]
        )
        box.append(self._labeled_row("hw_machine_label", self.machine_dd))

        self.gpu_detected_lbl = Gtk.Label(xalign=0.0, wrap=True)
        self.gpu_detected_lbl.add_css_class("dim-note")
        box.append(self._labeled_row("hw_gpu_detected", self.gpu_detected_lbl))

        self.gpu_dd, self.gpu_codes = self._make_dropdown(
            [
                ("amd", "hw_gpu_amd"),
                ("nvidia", "hw_gpu_nvidia"),
                ("intel", "hw_gpu_intel"),
                ("hybrid", "hw_gpu_hybrid"),
            ]
        )
        box.append(self._labeled_row("hw_gpu_label", self.gpu_dd))

        box.append(self._make_section_label("hw_mon_section"))
        self.mon_detected_lbl = Gtk.Label(xalign=0.0, wrap=True)
        self.mon_detected_lbl.add_css_class("dim-note")
        box.append(self._labeled_row("hw_mon_detected_list", self.mon_detected_lbl))

        self.mon_model_entry = Gtk.Entry()
        box.append(self._labeled_row("hw_mon_model", self.mon_model_entry))

        self.mon_res_entry = Gtk.Entry()
        box.append(self._labeled_row("hw_mon_res", self.mon_res_entry))

        self.mon_hz_spin = Gtk.SpinButton.new_with_range(24, 540, 1)
        box.append(self._labeled_row("hw_mon_hz", self.mon_hz_spin))

        self.mon_scale_spin = Gtk.SpinButton.new_with_range(0.5, 3.0, 0.25)
        self.mon_scale_spin.set_digits(2)
        box.append(self._labeled_row("hw_mon_scale", self.mon_scale_spin))

        w_vrr, self.vrr_chk = self._make_check("hw_mon_vrr")
        box.append(w_vrr)
        w_hdr, self.hdr_chk = self._make_check("hw_mon_hdr")
        box.append(w_hdr)

        box.append(self._make_section_label("hw_input_section"))
        self.kb_layout_entry = Gtk.Entry()
        box.append(self._labeled_row("hw_kb_layout", self.kb_layout_entry))

        self.kb_variant_entry = Gtk.Entry()
        box.append(self._labeled_row("hw_kb_variant", self.kb_variant_entry))

        w_nat, self.tp_natural_chk = self._make_check("hw_tp_natural")
        box.append(w_nat)
        w_tap, self.tp_tap_chk = self._make_check("hw_tp_tap")
        box.append(w_tap)
        return sw

    def _build_step2(self) -> Gtk.Widget:
        sw, box = self._scrolled_page()
        hdr = Gtk.Label(xalign=0.0)
        hdr.add_css_class("step-header")
        self._bind_text(hdr.set_text, "step_2_title")
        box.append(hdr)
        box.append(self._make_note_label("drv_intro"))

        w_gpu, self.drv_gpu_chk = self._make_check("drv_install_gpu", "drv_install_gpu_desc")
        box.append(w_gpu)

        w_v32, self.drv_v32_chk = self._make_check("drv_vulkan32", "drv_vulkan32_desc")
        box.append(w_v32)

        w_fsr, self.drv_fsr_chk = self._make_check("drv_fsr", "drv_fsr_desc")
        box.append(w_fsr)

        self.fsr_sharp_spin = Gtk.SpinButton.new_with_range(0, 5, 1)
        self.fsr_sharp_row = self._labeled_row("drv_fsr_sharpness", self.fsr_sharp_spin)
        self.fsr_sharp_row.set_margin_start(26)
        box.append(self.fsr_sharp_row)
        self.drv_fsr_chk.connect("toggled", lambda btn: self.fsr_sharp_row.set_sensitive(btn.get_active()))

        w_gs, self.drv_gs_chk = self._make_check("drv_gamescope")
        box.append(w_gs)
        w_gm, self.drv_gm_chk = self._make_check("drv_gamemode")
        box.append(w_gm)
        w_mh, self.drv_mh_chk = self._make_check("drv_mangohud")
        box.append(w_mh)
        w_gu, self.drv_utils_chk = self._make_check("drv_gaming_utils")
        box.append(w_gu)
        return sw

    def _build_step3_desktop(self) -> Gtk.Widget:
        sw, box = self._scrolled_page()
        hdr = Gtk.Label(xalign=0.0)
        hdr.add_css_class("step-header")
        self._bind_text(hdr.set_text, "step_3_title")
        box.append(hdr)
        box.append(self._make_note_label("desk_intro"))

        w_hypr, self.desk_hypr_chk = self._make_check("desk_hyprland", "desk_hyprland_desc")
        box.append(w_hypr)

        w_cael, self.desk_cael_chk = self._make_check("desk_caelestia", "desk_caelestia_desc")
        box.append(w_cael)

        w_ww, self.desk_ww_chk = self._make_check("desk_waywallen", "desk_waywallen_desc")
        box.append(w_ww)

        w_kitty, self.desk_kitty_chk = self._make_check("desk_kitty", "desk_kitty_desc")
        box.append(w_kitty)

        w_sync, self.desk_sync_chk = self._make_check("desk_app_sync", "desk_app_sync_desc")
        box.append(w_sync)

        w_scripts, self.desk_scripts_chk = self._make_check("desk_scripts")
        box.append(w_scripts)

        w_wp, self.desk_wp_chk = self._make_check("desk_wallpaper")
        box.append(w_wp)

        w_def_sess, self.desk_default_session_chk = self._make_check("desk_default_session", "desk_default_session_desc")
        box.append(w_def_sess)

        w_auto, self.desk_autologin_chk = self._make_check("desk_autologin", "desk_autologin_desc")
        box.append(w_auto)
        return sw

    def _build_step4_prefs(self) -> Gtk.Widget:
        sw, box = self._scrolled_page()
        hdr = Gtk.Label(xalign=0.0)
        hdr.add_css_class("step-header")
        self._bind_text(hdr.set_text, "step_4_title")
        box.append(hdr)
        box.append(self._make_note_label("pref_intro"))

        box.append(self._make_section_label("pref_mod_section"))
        w_desk, self.mod_desk_chk = self._make_check("pref_mod_desktop")
        box.append(w_desk)

        w_snap, self.mod_snap_chk = self._make_check("pref_mod_snapshots")
        box.append(w_snap)
        self.snap_warn_lbl = self._make_note_label("pref_mod_snapshots_warn")
        self.snap_warn_lbl.set_margin_start(26)
        box.append(self.snap_warn_lbl)

        w_gmon, self.mod_gmon_chk = self._make_check("pref_mod_gamemon")
        box.append(w_gmon)
        w_core, self.mod_core_chk = self._make_check("pref_mod_core")
        box.append(w_core)

        box.append(self._make_section_label("pref_sys_section"))
        self.browser_dd, self.browser_codes = self._make_dropdown(
            [
                ("none", "pref_browser_none"),
                ("firefox", "pref_browser_firefox"),
                ("chromium", "pref_browser_chromium"),
                ("brave", "pref_browser_brave"),
            ]
        )
        box.append(self._labeled_row("pref_browser_label", self.browser_dd))

        w_cli, self.opt_cli_chk = self._make_check("pref_opt_pkgs")
        box.append(w_cli)

        self.power_dd, self.power_codes = self._make_dropdown(
            [
                ("keep", "pref_power_keep"),
                ("performance", "pref_power_performance"),
                ("balanced", "pref_power_balanced"),
                ("powersave", "pref_power_powersave"),
            ]
        )
        box.append(self._labeled_row("pref_power_label", self.power_dd))

        box.append(self._make_section_label("pref_theme_section"))
        self.theme_dd, self.theme_codes = self._make_dropdown(
            [("default", "pref_theme_default"), ("vivid", "pref_theme_vivid")]
        )
        box.append(self._labeled_row("pref_theme_preset", self.theme_dd))

        w_gl, self.glass_chk = self._make_check("pref_glass")
        box.append(w_gl)
        w_init, self.init_cfg_chk = self._make_check("pref_init_configs")
        box.append(w_init)

        box.append(self._make_section_label("pref_perf_section"))
        w_iso, self.isolate_old_chk = self._make_check("pref_isolate_old", "pref_isolate_old_desc")
        box.append(w_iso)
        w_auto_apps, self.preserve_autostart_chk = self._make_check("pref_preserve_autostart")
        box.append(w_auto_apps)
        w_opt_pwr, self.optimize_power_chk = self._make_check("pref_optimize_power")
        box.append(w_opt_pwr)
        w_rem_old, self.remove_old_pkgs_chk = self._make_check("pref_remove_old_pkgs", "pref_remove_old_pkgs_desc")
        box.append(w_rem_old)
        self.remove_old_warn_lbl = Gtk.Label(xalign=0.0, wrap=True)
        self.remove_old_warn_lbl.add_css_class("error-banner")
        self.remove_old_warn_lbl.set_margin_start(26)
        self.remove_old_warn_lbl.set_visible(False)
        box.append(self.remove_old_warn_lbl)
        self.remove_old_pkgs_chk.connect("toggled", self._on_remove_old_toggled)

        box.append(self._make_section_label("pref_dualboot_section"))
        w_db, self.dualboot_chk = self._make_check("pref_dualboot_enable")
        box.append(w_db)

        self.db_fields_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.db_fields_box.set_margin_start(26)
        self.db_win_mount_entry = Gtk.Entry()
        self.db_win_user_entry = Gtk.Entry()
        self.db_hdd_entry = Gtk.Entry()
        self.db_fields_box.append(self._labeled_row("pref_dualboot_win_mount", self.db_win_mount_entry))
        self.db_fields_box.append(self._labeled_row("pref_dualboot_win_user", self.db_win_user_entry))
        self.db_fields_box.append(self._labeled_row("pref_dualboot_hdd", self.db_hdd_entry))
        box.append(self.db_fields_box)
        self.dualboot_chk.connect("toggled", lambda btn: self.db_fields_box.set_sensitive(btn.get_active()))
        return sw

    def _build_step5_summary(self) -> Gtk.Widget:
        sw, box = self._scrolled_page()
        hdr = Gtk.Label(xalign=0.0)
        hdr.add_css_class("step-header")
        self._bind_text(hdr.set_text, "step_5_title")
        box.append(hdr)
        box.append(self._make_note_label("sum_intro"))

        w_dry, self.dry_run_chk = self._make_check("sum_dry_run")
        self.dry_run_chk.connect("toggled", self._on_dry_run_toggled)
        box.append(w_dry)

        box.append(self._make_section_label("sum_preflight_header"))
        pre_sw = Gtk.ScrolledWindow()
        pre_sw.set_min_content_height(95)
        self.preflight_view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.preflight_view.add_css_class("mono-box")
        pre_sw.set_child(self.preflight_view)
        box.append(pre_sw)

        box.append(self._make_section_label("sum_plan_header"))
        plan_sw = Gtk.ScrolledWindow()
        plan_sw.set_min_content_height(170)
        plan_sw.set_vexpand(True)
        self.plan_view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.plan_view.add_css_class("mono-box")
        plan_sw.set_child(self.plan_view)
        box.append(plan_sw)

        self.progress_bar = Gtk.ProgressBar(show_text=True)
        box.append(self.progress_bar)

        self.status_lbl = Gtk.Label(
            xalign=0.0,
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            max_width_chars=80,
        )
        box.append(self.status_lbl)

        box.append(self._make_section_label("sum_log_header"))
        log_sw = Gtk.ScrolledWindow()
        log_sw.set_min_content_height(160)
        log_sw.set_vexpand(True)
        self.log_view = Gtk.TextView(editable=False, cursor_visible=False, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        self.log_view.add_css_class("mono-box")
        log_buf = self.log_view.get_buffer()
        self._log_end_mark = log_buf.create_mark("log_end", log_buf.get_end_iter(), False)
        log_sw.set_child(self.log_view)
        box.append(log_sw)
        return sw

    def _populate_from_config(self) -> None:
        self.rootfs_value_lbl.set_text(self.profile.root_fstype)
        self.cpu_entry.set_text(self.cfg.cpu_model)
        self.machine_dd.set_selected(self.machine_codes.index(self.cfg.machine_type))
        self.gpu_detected_lbl.set_text(", ".join(self.profile.gpu_names) if self.profile.gpu_names else "-")
        self.gpu_dd.set_selected(self.gpu_codes.index(self.cfg.gpu_profile))

        self.mon_model_entry.set_text(self.cfg.monitor_model)
        self.mon_res_entry.set_text(self.cfg.monitor_res)
        self.mon_hz_spin.set_value(float(self.cfg.monitor_hz))
        self.mon_scale_spin.set_value(float(self.cfg.monitor_scale))
        self.vrr_chk.set_active(self.cfg.enable_vrr)
        self.hdr_chk.set_active(self.cfg.enable_hdr)
        self.kb_layout_entry.set_text(self.cfg.kb_layout)
        self.kb_variant_entry.set_text(self.cfg.kb_variant)
        self.tp_natural_chk.set_active(self.cfg.touchpad_natural_scroll)
        self.tp_tap_chk.set_active(self.cfg.touchpad_tap_to_click)

        self.drv_gpu_chk.set_active(self.cfg.install_gpu_drivers)
        self.drv_v32_chk.set_active(self.cfg.install_vulkan32)
        self.drv_fsr_chk.set_active(self.cfg.enable_fsr)
        self.fsr_sharp_spin.set_value(float(self.cfg.fsr_sharpness))
        self.fsr_sharp_row.set_sensitive(self.cfg.enable_fsr)
        self.drv_gs_chk.set_active(self.cfg.install_gamescope)
        self.drv_gm_chk.set_active(self.cfg.install_gamemode)
        self.drv_mh_chk.set_active(self.cfg.install_mangohud)
        self.drv_utils_chk.set_active(self.cfg.install_gaming_utils)

        self.desk_hypr_chk.set_active(self.cfg.install_hyprland_stack)
        self.desk_cael_chk.set_active(self.cfg.install_caelestia_shell)
        self.desk_ww_chk.set_active(self.cfg.install_waywallen)
        self.desk_kitty_chk.set_active(self.cfg.install_kitty_config)
        self.desk_sync_chk.set_active(self.cfg.install_app_theme_sync)
        self.desk_scripts_chk.set_active(self.cfg.install_desktop_scripts)
        self.desk_wp_chk.set_active(self.cfg.install_default_wallpaper)
        self.desk_default_session_chk.set_active(self.cfg.set_default_session)
        self.desk_autologin_chk.set_active(self.cfg.enable_autologin)

        self.mod_desk_chk.set_active(self.cfg.install_desktop_tools)
        self.mod_snap_chk.set_active(self.cfg.install_snapshots)
        self.snap_warn_lbl.set_visible(self.profile.root_fstype != "btrfs" or self.cfg.effective_family() != "fedora")
        self.mod_gmon_chk.set_active(self.cfg.install_game_monitor)
        self.mod_core_chk.set_active(self.cfg.install_core_shadow)

        self.browser_dd.set_selected(self.browser_codes.index(self.cfg.browser))
        self.opt_cli_chk.set_active(self.cfg.install_extra_cli)
        self.power_dd.set_selected(self.power_codes.index(self.cfg.power_profile))
        self.theme_dd.set_selected(self.theme_codes.index(self.cfg.theme_preset))
        self.glass_chk.set_active(self.cfg.enable_liquid_glass)
        self.init_cfg_chk.set_active(self.cfg.create_starter_configs)
        self.isolate_old_chk.set_active(self.cfg.isolate_old_desktop)
        self.preserve_autostart_chk.set_active(self.cfg.preserve_user_autostart)
        self.optimize_power_chk.set_active(self.cfg.optimize_power_daemon)
        self.remove_old_pkgs_chk.set_active(self.cfg.remove_old_desktop_pkgs)
        self._update_remove_old_warning()

        self.dualboot_chk.set_active(self.cfg.enable_dualboot)
        self.db_win_mount_entry.set_text(self.cfg.dualboot_win_mount)
        self.db_win_user_entry.set_text(self.cfg.dualboot_win_user)
        self.db_hdd_entry.set_text(self.cfg.dualboot_hdd)
        self.db_fields_box.set_sensitive(self.cfg.enable_dualboot)

        self.dry_run_chk.set_active(self.cfg.dry_run)

    def _collect_into_config(self) -> bool:
        self.error_label.set_visible(False)
        res_txt = self.mon_res_entry.get_text().strip()
        self.cfg.monitor_res = res_txt
        try:
            self.cfg.parse_resolution()
        except ValueError:
            self.error_label.set_text(self.tr.t("err_invalid_res", val=res_txt))
            self.error_label.set_visible(True)
            return False

        self.cfg.cpu_model = self.cpu_entry.get_text().strip()
        self.cfg.machine_type = self.machine_codes[self.machine_dd.get_selected()]
        self.cfg.gpu_profile = self.gpu_codes[self.gpu_dd.get_selected()]
        self.cfg.monitor_model = self.mon_model_entry.get_text().strip()
        self.cfg.monitor_hz = int(self.mon_hz_spin.get_value_as_int())
        self.cfg.monitor_scale = round(float(self.mon_scale_spin.get_value()), 2)
        self.cfg.enable_vrr = self.vrr_chk.get_active()
        self.cfg.enable_hdr = self.hdr_chk.get_active()
        self.cfg.kb_layout = self.kb_layout_entry.get_text().strip() or "us"
        self.cfg.kb_variant = self.kb_variant_entry.get_text().strip()
        self.cfg.touchpad_natural_scroll = self.tp_natural_chk.get_active()
        self.cfg.touchpad_tap_to_click = self.tp_tap_chk.get_active()

        self.cfg.install_gpu_drivers = self.drv_gpu_chk.get_active()
        self.cfg.install_vulkan32 = self.drv_v32_chk.get_active()
        self.cfg.enable_fsr = self.drv_fsr_chk.get_active()
        self.cfg.fsr_sharpness = int(self.fsr_sharp_spin.get_value_as_int())
        self.cfg.install_gamescope = self.drv_gs_chk.get_active()
        self.cfg.install_gamemode = self.drv_gm_chk.get_active()
        self.cfg.install_mangohud = self.drv_mh_chk.get_active()
        self.cfg.install_gaming_utils = self.drv_utils_chk.get_active()

        self.cfg.install_hyprland_stack = self.desk_hypr_chk.get_active()
        self.cfg.install_caelestia_shell = self.desk_cael_chk.get_active()
        self.cfg.install_waywallen = self.desk_ww_chk.get_active()
        self.cfg.install_kitty_config = self.desk_kitty_chk.get_active()
        self.cfg.install_app_theme_sync = self.desk_sync_chk.get_active()
        self.cfg.install_desktop_scripts = self.desk_scripts_chk.get_active()
        self.cfg.install_default_wallpaper = self.desk_wp_chk.get_active()
        self.cfg.set_default_session = self.desk_default_session_chk.get_active()
        self.cfg.enable_autologin = self.desk_autologin_chk.get_active()

        self.cfg.install_desktop_tools = self.mod_desk_chk.get_active()
        self.cfg.install_snapshots = self.mod_snap_chk.get_active()
        self.cfg.install_game_monitor = self.mod_gmon_chk.get_active()
        self.cfg.install_core_shadow = self.mod_core_chk.get_active()

        self.cfg.browser = self.browser_codes[self.browser_dd.get_selected()]
        self.cfg.install_extra_cli = self.opt_cli_chk.get_active()
        self.cfg.power_profile = self.power_codes[self.power_dd.get_selected()]
        self.cfg.theme_preset = self.theme_codes[self.theme_dd.get_selected()]
        self.cfg.enable_liquid_glass = self.glass_chk.get_active()
        self.cfg.create_starter_configs = self.init_cfg_chk.get_active()
        self.cfg.isolate_old_desktop = self.isolate_old_chk.get_active()
        self.cfg.preserve_user_autostart = self.preserve_autostart_chk.get_active()
        self.cfg.optimize_power_daemon = self.optimize_power_chk.get_active()
        self.cfg.remove_old_desktop_pkgs = self.remove_old_pkgs_chk.get_active()

        self.cfg.enable_dualboot = self.dualboot_chk.get_active()
        self.cfg.dualboot_win_mount = self.db_win_mount_entry.get_text().strip()
        self.cfg.dualboot_win_user = self.db_win_user_entry.get_text().strip()
        self.cfg.dualboot_hdd = self.db_hdd_entry.get_text().strip()
        self.cfg.dry_run = self.dry_run_chk.get_active()

        errs, _ = collect_preflight_report(self.cfg, self.profile, self.tr, check_live_resources=False)
        if errs:
            self.error_label.set_text(errs[0])
            self.error_label.set_visible(True)
            return False
        return True

    def _refresh_translations(self) -> None:
        for hook in self._i18n_hooks:
            hook()
        self.set_title(self.tr.t("app_title"))
        self.lang_btn.set_label(self.tr.t("lang_toggle_btn"))
        self.lang_btn.set_tooltip_text(self.tr.t("lang_toggle_tooltip"))
        self.distro_value_lbl.set_text(format_distro_summary(self.profile, self.tr))
        supported = self._is_supported_distro()
        self.unsupported_banner.set_visible(not supported)
        if not supported:
            self.unsupported_banner.set_text(
                self.tr.t("hw_distro_unsupported_banner", name=self.profile.distro_name)
            )
        if self.profile.monitors:
            self.mon_detected_lbl.set_text("\n".join(m.summary() for m in self.profile.monitors))
        else:
            self.mon_detected_lbl.set_text(self.tr.t("hw_mon_none"))
        self._update_remove_old_warning()
        self._update_apply_button_label()
        self.status_lbl.set_text(self.tr.t(self._status_key, **self._status_kwargs))
        if self._step_index == LAST_STEP:
            self._rebuild_summary_preview()

    def _update_apply_button_label(self) -> None:
        key = "btn_run_dry" if self.dry_run_chk.get_active() else "btn_apply"
        self.apply_btn.set_label(self.tr.t(key))

    def _on_toggle_lang(self, *_args: object) -> None:
        self.tr.toggle()
        self._refresh_translations()

    def _on_dry_run_toggled(self, *_args: object) -> None:
        self.cfg.dry_run = self.dry_run_chk.get_active()
        self._update_apply_button_label()
        if self._step_index == LAST_STEP:
            self._rebuild_summary_preview()

    def _on_remove_old_toggled(self, *_args: object) -> None:
        self._update_remove_old_warning()

    def _update_remove_old_warning(self) -> None:
        if not self.remove_old_pkgs_chk.get_active():
            self.remove_old_warn_lbl.set_visible(False)
            return
        _, pkgs = detect_removable_old_packages(self.cfg.effective_family())
        if not pkgs:
            self.remove_old_warn_lbl.set_visible(False)
            return
        preview = ", ".join(pkgs[:10]) + (f" (+{len(pkgs) - 10})" if len(pkgs) > 10 else "")
        self.remove_old_warn_lbl.set_text(
            self.tr.t("pref_remove_old_pkgs_warn", count=len(pkgs), pkgs=preview)
        )
        self.remove_old_warn_lbl.set_visible(True)

    def _on_redetect(self, *_args: object) -> None:
        if self._running:
            return
        keep_dry = self.dry_run_chk.get_active()
        self.profile = detect_system()
        self.cfg = SetupConfig.from_profile(self.profile)
        self.cfg.dry_run = keep_dry
        self._populate_from_config()
        self._refresh_translations()
        self._update_step_nav()

    def _update_step_nav(self) -> None:
        self.stack.set_visible_child_name(f"step{self._step_index}")
        for idx, lbl in enumerate(self.step_labels):
            if idx == self._step_index:
                lbl.set_markup(f"<b>{GLib.markup_escape_text(self.tr.t(f'step_{idx + 1}_title'))}</b>")
            else:
                lbl.set_text(self.tr.t(f"step_{idx + 1}_title"))
        self.redetect_btn.set_visible(self._step_index == 0)
        self.back_btn.set_sensitive(self._step_index > 0 and not self._running)
        self.next_btn.set_visible(self._step_index < LAST_STEP)
        self.apply_btn.set_visible(self._step_index == LAST_STEP)
        self.apply_btn.set_sensitive((not self._running) and self._is_supported_distro())
        if self._step_index == LAST_STEP:
            self._rebuild_summary_preview()

    def _on_back(self, *_args: object) -> None:
        if self._step_index > 0 and not self._running:
            self.error_label.set_visible(False)
            self._step_index -= 1
            self._update_step_nav()

    def _on_next(self, *_args: object) -> None:
        if self._running:
            return
        if not self._collect_into_config():
            return
        if self._step_index < LAST_STEP:
            self._step_index += 1
            self._update_step_nav()

    def _rebuild_summary_preview(self) -> None:
        if not self._collect_into_config():
            self.apply_btn.set_sensitive(False)
            return
        if not self._is_supported_distro():
            self._current_plan = []
            self._has_blocking_errors = True
            self.preflight_view.get_buffer().set_text(
                self.tr.t("hw_distro_unsupported_banner", name=self.profile.distro_name)
            )
            self.plan_view.get_buffer().set_text(
                self.tr.t("hw_distro_unsupported_banner", name=self.profile.distro_name)
            )
            self.apply_btn.set_sensitive(False)
            return

        errs, warns = collect_preflight_report(self.cfg, self.profile, self.tr)
        self._has_blocking_errors = len(errs) > 0
        pre_lines: list[str] = []
        for e in errs:
            pre_lines.append(f"[ERROR] {e}")
        for w in warns:
            pre_lines.append(f"- {w}")
        if not pre_lines:
            pre_lines.append(self.tr.t("sum_preflight_ok"))
        self.preflight_view.get_buffer().set_text("\n".join(pre_lines))

        self._current_plan = build_plan(self.cfg, self.tr, self.repo_dir)
        lines: list[str] = []
        if not self._current_plan:
            lines.append(self.tr.t("sum_plan_nothing"))
        else:
            for idx, act in enumerate(self._current_plan, start=1):
                lines.append(f"{idx}. {act.title}")
                lines.append(f"   {act.preview}")
        self.plan_view.get_buffer().set_text("\n".join(lines))
        self.apply_btn.set_sensitive((not self._running) and self._is_supported_distro() and (not self._has_blocking_errors))

    def _append_log(self, line: str) -> bool:
        buf = self.log_view.get_buffer()
        if buf.get_line_count() > 4000:
            start_iter = buf.get_start_iter()
            trim_iter = buf.get_iter_at_line(500)[1]
            buf.delete(start_iter, trim_iter)
        end_iter = buf.get_end_iter()
        buf.insert(end_iter, line + "\n")
        if self._log_end_mark is None:
            self._log_end_mark = buf.create_mark("log_end", buf.get_end_iter(), False)
        else:
            buf.move_mark(self._log_end_mark, buf.get_end_iter())
        self.log_view.scroll_to_mark(self._log_end_mark, 0.0, False, 0.0, 1.0)
        return False

    def _set_progress(self, idx: int, total: int, title: str) -> bool:
        if total <= 0:
            self.progress_bar.set_fraction(1.0)
            return False
        frac = max(0.0, min(1.0, (idx - 1) / total))
        self.progress_bar.set_fraction(frac)
        self.progress_bar.set_text(f"{int(frac * 100)}%")
        self._status_key = "sum_status_running"
        self._status_kwargs = {"idx": idx, "total": total, "title": title}
        self.status_lbl.set_text(self.tr.t(self._status_key, **self._status_kwargs))
        return False

    def _on_close_request(self, *_args: object) -> bool:
        return self._running

    def _show_completion_dialog(self) -> None:
        dlg = Gtk.Window(transient_for=self, modal=True, resizable=False)
        dlg.set_title(self.tr.t("done_dialog_title"))
        dlg.set_default_size(480, -1)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(20)
        box.set_margin_bottom(18)
        box.set_margin_start(22)
        box.set_margin_end(22)
        dlg.set_child(box)

        title_lbl = Gtk.Label(xalign=0.0, wrap=True)
        title_lbl.add_css_class("step-header")
        title_lbl.set_text(self.tr.t("done_dialog_title"))
        box.append(title_lbl)

        body_key = "done_dialog_body_default" if self.cfg.set_default_session else "done_dialog_body_manual"
        body_lbl = Gtk.Label(xalign=0.0, wrap=True)
        body_lbl.set_text(self.tr.t(body_key))
        box.append(body_lbl)

        err_lbl = Gtk.Label(xalign=0.0, wrap=True)
        err_lbl.add_css_class("error-banner")
        err_lbl.set_visible(False)
        box.append(err_lbl)

        btn_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        btn_row.set_halign(Gtk.Align.END)

        later_btn = Gtk.Button(label=self.tr.t("btn_later"))
        later_btn.connect("clicked", lambda *_: dlg.close())
        btn_row.append(later_btn)

        logout_btn = Gtk.Button(label=self.tr.t("btn_logout_now"))

        def _do_logout(*_args: object) -> None:
            ok_act, err = trigger_logout()
            if not ok_act:
                err_lbl.set_text(self.tr.t("err_power_action", action=self.tr.t("btn_logout_now"), error=err))
                err_lbl.set_visible(True)

        logout_btn.connect("clicked", _do_logout)
        btn_row.append(logout_btn)

        reboot_btn = Gtk.Button(label=self.tr.t("btn_reboot_now"))
        reboot_btn.add_css_class("suggested-action")

        def _do_reboot(*_args: object) -> None:
            ok_act, err = trigger_reboot()
            if not ok_act:
                err_lbl.set_text(self.tr.t("err_power_action", action=self.tr.t("btn_reboot_now"), error=err))
                err_lbl.set_visible(True)

        reboot_btn.connect("clicked", _do_reboot)
        btn_row.append(reboot_btn)

        box.append(btn_row)
        dlg.present()

    def _finish_run(self, ok: bool, dry_run: bool, err_msg: str, failed_idx: int, total: int) -> bool:
        self._running = False
        self.close_btn.set_sensitive(True)
        self.back_btn.set_sensitive(True)
        self.apply_btn.set_sensitive(self._is_supported_distro())
        self.dry_run_chk.set_sensitive(True)
        self.lang_btn.set_sensitive(True)
        if ok:
            self.progress_bar.set_fraction(1.0)
            self.progress_bar.set_text("100%")
            if dry_run:
                self._status_key = "sum_status_done_dry"
            elif self.cfg.set_default_session:
                self._status_key = "sum_status_done_default"
            else:
                self._status_key = "sum_status_done_real"
            self._status_kwargs = {}
        else:
            short_err = err_msg if len(err_msg) <= 140 else f"{err_msg[:137]}..."
            self._status_key = "sum_status_failed"
            self._status_kwargs = {"idx": failed_idx, "total": total, "error": short_err}
        self.status_lbl.set_text(self.tr.t(self._status_key, **self._status_kwargs))
        if ok and not dry_run:
            self._show_completion_dialog()
        return False

    def _on_apply(self, *_args: object) -> None:
        if self._running or not self._is_supported_distro():
            return
        if not self._collect_into_config():
            return
        self._rebuild_summary_preview()
        if self._has_blocking_errors:
            return
        plan = list(self._current_plan)
        dry_run = self.cfg.dry_run

        self._running = True
        self.close_btn.set_sensitive(False)
        self.back_btn.set_sensitive(False)
        self.apply_btn.set_sensitive(False)
        self.dry_run_chk.set_sensitive(False)
        self.log_view.get_buffer().set_text("")
        self.progress_bar.set_fraction(0.0)
        self.progress_bar.set_text("0%")

        last_step = [1]

        def _worker() -> None:
            def _log(msg: str) -> None:
                GLib.idle_add(self._append_log, msg)

            def _prog(i: int, tot: int, title: str) -> None:
                last_step[0] = i
                GLib.idle_add(self._set_progress, i, tot, title)

            try:
                execute_plan(plan, dry_run=dry_run, on_log=_log, on_progress=_prog)
            except Exception as exc:
                GLib.idle_add(self._append_log, f"ERROR: {exc}")
                GLib.idle_add(self._finish_run, False, dry_run, str(exc), last_step[0], len(plan))
                return
            GLib.idle_add(self._finish_run, True, dry_run, "", 0, len(plan))

        threading.Thread(target=_worker, daemon=True).start()


def run_gtk_wizard(repo_dir: Path, *, lang: str = "en", initial_dry_run: bool = False) -> int:
    tr = Translator(lang)
    app = Gtk.Application(application_id="org.featheryone.Setup")

    def _on_activate(application: Gtk.Application) -> None:
        existing = application.get_windows()
        if existing:
            existing[0].present()
            return
        win = WizardWindow(application, repo_dir, tr, initial_dry_run=initial_dry_run)
        win.present()

    app.connect("activate", _on_activate)
    return int(app.run([]))
