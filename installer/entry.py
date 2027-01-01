"""Shared launcher entrypoint for repo script and standalone compiled ELF release binary."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import signal
import sys

if hasattr(signal, "SIGPIPE"):
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)

from installer.cli import run_cli_wizard
from installer.executor import is_valid_repo_dir, restore_backup
from installer.i18n import Translator


def resolve_launch_dir(default_dir: Path | None = None) -> Path:
    exe_env = os.environ.get("FEATHERY_SETUP_EXE")
    if exe_env:
        cand = Path(exe_env).resolve().parent
        if is_valid_repo_dir(cand):
            return cand
    if default_dir is not None and is_valid_repo_dir(default_dir):
        return default_dir
    cwd = Path.cwd()
    if is_valid_repo_dir(cwd):
        return cwd
    return default_dir or cwd


def _can_start_gtk() -> bool:
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return False
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        return bool(Gtk.init_check())
    except Exception:
        return False


def _relaunch_in_terminal_if_needed(argv: list[str]) -> bool:
    """If double-clicked from a file manager on a machine without GTK 4, open a terminal window."""
    if sys.stdin.isatty():
        return False
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        return False
    self_exe = os.environ.get("FEATHERY_SETUP_EXE") or sys.argv[0]
    if not self_exe:
        return False
    cmd_args = [self_exe, "--cli", *argv]
    terminals: list[tuple[str, list[str]]] = [
        ("kitty", ["kitty", "--title", "FeatheryOneOS Setup", "--", *cmd_args]),
        ("ptyxis", ["ptyxis", "--", *cmd_args]),
        ("konsole", ["konsole", "-e", *cmd_args]),
        ("gnome-terminal", ["gnome-terminal", "--", *cmd_args]),
        ("xfce4-terminal", ["xfce4-terminal", "-x", *cmd_args]),
        ("alacritty", ["alacritty", "-e", *cmd_args]),
        ("foot", ["foot", *cmd_args]),
        ("xterm", ["xterm", "-e", *cmd_args]),
    ]
    for bin_name, full in terminals:
        if shutil.which(bin_name):
            os.execvp(bin_name, full)
    return False


def main(argv: list[str] | None = None, default_dir: Path | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="feathery-setup",
        description="Guided hardware, driver and desktop setup wizard for FeatheryOneOS.",
    )
    parser.add_argument(
        "--lang",
        default=os.environ.get("FEATHERY_LANG", "en"),
        help="Initial interface language: en (default) or pt-BR",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Enable dry-run mode (simulate commands and file writes without changing the system)",
    )
    parser.add_argument(
        "--cli",
        action="store_true",
        help="Run the interactive terminal wizard instead of the GTK 4 window",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Accept defaults and execute without interactive prompts (implies --cli)",
    )
    parser.add_argument(
        "--profile",
        choices=("full", "minimal"),
        default=None,
        help="Preset profile for non-interactive or CLI runs (full or minimal)",
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Alias for --cli --yes (run using auto-detected defaults without prompting)",
    )
    parser.add_argument(
        "--restore",
        nargs="?",
        const="latest",
        default=None,
        metavar="TIMESTAMP",
        help="Restore backed-up configs from ~/.local/share/featheryone/backup-<TIMESTAMP> (default: latest)",
    )
    args = parser.parse_args(raw_argv)
    tr = Translator(args.lang)

    if args.restore is not None:
        ok, chosen, avail = restore_backup(args.restore)
        if not ok:
            if not avail:
                print(tr.t("restore_none"), file=sys.stderr)
            else:
                print(tr.t("restore_not_found", ts=args.restore, avail=", ".join(avail)), file=sys.stderr)
            return 1
        print(tr.t("restore_done", path=str(chosen)))
        return 0

    repo_dir = resolve_launch_dir(default_dir)
    non_interactive = bool(args.non_interactive or args.yes)

    if args.cli or non_interactive:
        return run_cli_wizard(
            repo_dir,
            lang=tr.lang,
            force_dry_run=args.dry_run,
            non_interactive=non_interactive,
            profile_preset=args.profile,
        )

    if not _can_start_gtk():
        _relaunch_in_terminal_if_needed(raw_argv)
        print(tr.t("cli_no_gui_notice"), file=sys.stderr)
        return run_cli_wizard(
            repo_dir,
            lang=tr.lang,
            force_dry_run=args.dry_run,
            non_interactive=False,
            profile_preset=args.profile,
        )

    from installer.ui import run_gtk_wizard

    return run_gtk_wizard(repo_dir, lang=tr.lang, initial_dry_run=args.dry_run)
