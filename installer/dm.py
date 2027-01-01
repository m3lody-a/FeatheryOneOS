"""Display manager detection and default/autologin session configuration."""
from __future__ import annotations

import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys


def detect_display_manager(root_prefix: Path = Path("/")) -> str:
    dm_unit = root_prefix / "etc/systemd/system/display-manager.service"
    try:
        if dm_unit.is_symlink() or dm_unit.exists():
            target = os.readlink(dm_unit) if dm_unit.is_symlink() else str(dm_unit)
            name = Path(target).name.lower()
            for dm_key, token in (
                ("sddm", "sddm"),
                ("plasmalogin", "plasmalogin"),
                ("gdm", "gdm"),
                ("lightdm", "lightdm"),
                ("greetd", "greetd"),
                ("ly", "ly"),
            ):
                if token in name:
                    return dm_key
    except OSError:
        pass

    if (root_prefix / "var/lib/sddm").is_dir() or (root_prefix / "etc/sddm.conf").is_file() or (root_prefix / "etc/sddm.conf.d").is_dir():
        return "sddm"
    if (root_prefix / "var/lib/plasmalogin").is_dir() or (root_prefix / "etc/plasmalogin.conf.d").is_dir():
        return "plasmalogin"
    if (root_prefix / "etc/gdm").is_dir() or (root_prefix / "etc/gdm3").is_dir() or (root_prefix / "var/lib/AccountsService").is_dir():
        return "gdm"
    if (root_prefix / "etc/lightdm").is_dir():
        return "lightdm"
    if (root_prefix / "etc/greetd").is_dir():
        return "greetd"
    return "none"


def upsert_ini_keys(existing_text: str, section: str, updates: dict[str, str]) -> str:
    """Update or insert keys inside an INI [section] while preserving comments and formatting."""
    lines = existing_text.splitlines()
    out: list[str] = []
    target_hdr = f"[{section}]".lower()
    in_section = False
    found_section = False
    remaining = dict(updates)

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if in_section and remaining:
                for k, v in remaining.items():
                    out.append(f"{k}={v}")
                remaining.clear()
            in_section = stripped.lower() == target_hdr
            if in_section:
                found_section = True
            out.append(line)
            continue

        if in_section and "=" in line and not stripped.startswith(("#", ";")):
            key = line.split("=", 1)[0].strip()
            matched = next((k for k in list(remaining) if k.lower() == key.lower()), None)
            if matched is not None:
                out.append(f"{matched}={remaining.pop(matched)}")
                continue
        out.append(line)

    if in_section and remaining:
        for k, v in remaining.items():
            out.append(f"{k}={v}")
        remaining.clear()

    if not found_section and remaining:
        if out and out[-1].strip():
            out.append("")
        out.append(f"[{section}]")
        for k, v in remaining.items():
            out.append(f"{k}={v}")

    return "\n".join(out) + ("\n" if out else "")


def _write_text_atomic(path: Path, content: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    tmp.write_text(content, encoding="utf-8")
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _sddm_has_autologin_block(root_prefix: Path) -> bool:
    candidates = [root_prefix / "etc/sddm.conf"]
    conf_dir = root_prefix / "etc/sddm.conf.d"
    if conf_dir.is_dir():
        candidates.extend(sorted(conf_dir.glob("*.conf")))
    for path in candidates:
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        in_auto = False
        for raw in text.splitlines():
            s = raw.strip()
            if s.startswith("[") and s.endswith("]"):
                in_auto = s.lower() == "[autologin]"
                continue
            if in_auto and "=" in s and not s.startswith(("#", ";")):
                k, v = [p.strip() for p in s.split("=", 1)]
                if k.lower() in ("session", "user") and v:
                    return True
    return False


def _chown_if_exists(path: Path, user_name: str) -> None:
    try:
        pw = pwd.getpwnam(user_name)
    except KeyError:
        return
    try:
        os.chown(path, pw.pw_uid, pw.pw_gid)
    except OSError:
        pass


def apply_login_session_root(
    root_prefix: Path,
    username: str,
    uid: int,
    *,
    set_default: bool,
    autologin: bool,
) -> list[str]:
    logs: list[str] = []
    if not (set_default or autologin):
        return logs

    session_file = root_prefix / "usr/share/wayland-sessions/featheryone.desktop"
    session_value = "/usr/share/wayland-sessions/featheryone.desktop"
    if root_prefix == Path("/") and not session_file.is_file():
        logs.append(f"Warning: {session_file} not found; skipping display manager session update.")
        return logs

    dm = detect_display_manager(root_prefix)
    logs.append(f"Detected display manager: {dm}")

    if dm == "sddm":
        if set_default:
            state_path = root_prefix / "var/lib/sddm/state.conf"
            existing = state_path.read_text(encoding="utf-8", errors="replace") if state_path.is_file() else ""
            updated = upsert_ini_keys(existing, "Last", {"Session": session_value, "User": username})
            _write_text_atomic(state_path, updated, 0o644)
            if root_prefix == Path("/"):
                _chown_if_exists(state_path.parent, "sddm")
                _chown_if_exists(state_path, "sddm")
            logs.append(f"Set SDDM default last session in {state_path} -> {session_value}")

        dropin = root_prefix / "etc/sddm.conf.d/60-featheryone.conf"
        if autologin:
            content = upsert_ini_keys("", "Autologin", {"User": username, "Session": "featheryone"})
            _write_text_atomic(dropin, content, 0o644)
            logs.append(f"Enabled SDDM autologin for {username} in {dropin}")
        elif set_default and _sddm_has_autologin_block(root_prefix):
            content = upsert_ini_keys("", "Autologin", {"Session": "featheryone"})
            _write_text_atomic(dropin, content, 0o644)
            logs.append(f"Updated SDDM [Autologin] Session=featheryone override in {dropin}")

    elif dm == "plasmalogin":
        if set_default:
            state_path = root_prefix / "var/lib/plasmalogin/state.conf"
            existing = state_path.read_text(encoding="utf-8", errors="replace") if state_path.is_file() else ""
            updated = upsert_ini_keys(existing, "Last", {"Session": session_value, "User": username})
            _write_text_atomic(state_path, updated, 0o644)
            logs.append(f"Set Plasma Login default session in {state_path} -> {session_value}")
        if autologin:
            dropin = root_prefix / "etc/plasmalogin.conf.d/60-featheryone.conf"
            content = upsert_ini_keys("", "Autologin", {"User": username, "Session": "featheryone.desktop"})
            _write_text_atomic(dropin, content, 0o644)
            logs.append(f"Enabled Plasma Login autologin for {username} in {dropin}")

    elif dm == "gdm":
        if set_default:
            if root_prefix == Path("/") and shutil.which("busctl"):
                res = subprocess.run(
                    [
                        "busctl",
                        "call",
                        "org.freedesktop.Accounts",
                        f"/org/freedesktop/Accounts/User{uid}",
                        "org.freedesktop.Accounts.User",
                        "SetSession",
                        "s",
                        "featheryone",
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if res.returncode == 0:
                    logs.append(f"Updated AccountsService session via D-Bus for {username} -> featheryone")
            acct_file = root_prefix / f"var/lib/AccountsService/users/{username}"
            existing = acct_file.read_text(encoding="utf-8", errors="replace") if acct_file.is_file() else ""
            updates = {"Session": "featheryone"}
            if "XSession=" in existing:
                updates["XSession"] = "featheryone"
            if "SystemAccount=" not in existing:
                updates["SystemAccount"] = "false"
            updated = upsert_ini_keys(existing, "User", updates)
            _write_text_atomic(acct_file, updated, 0o644)
            logs.append(f"Set GDM/AccountsService session in {acct_file} -> featheryone")
        if autologin:
            gdm_conf = root_prefix / "etc/gdm3/custom.conf"
            if not (root_prefix / "etc/gdm3").is_dir() and (root_prefix / "etc/gdm").is_dir():
                gdm_conf = root_prefix / "etc/gdm/custom.conf"
            existing = gdm_conf.read_text(encoding="utf-8", errors="replace") if gdm_conf.is_file() else ""
            updated = upsert_ini_keys(
                existing,
                "daemon",
                {"AutomaticLoginEnable": "True", "AutomaticLogin": username},
            )
            _write_text_atomic(gdm_conf, updated, 0o644)
            logs.append(f"Enabled GDM autologin for {username} in {gdm_conf}")

    elif dm == "lightdm":
        dropin = root_prefix / "etc/lightdm/lightdm.conf.d/60-featheryone.conf"
        existing = dropin.read_text(encoding="utf-8", errors="replace") if dropin.is_file() else ""
        updates: dict[str, str] = {"user-session": "featheryone"}
        if autologin:
            updates["autologin-user"] = username
        updated = upsert_ini_keys(existing, "Seat:*", updates)
        _write_text_atomic(dropin, updated, 0o644)
        logs.append(f"Configured LightDM session in {dropin}")

    elif dm == "greetd":
        logs.append("greetd detected: configure /etc/greetd/config.toml to run /usr/local/bin/featheryone-session.")
    else:
        logs.append("No supported graphical display manager detected; start FeatheryOne with /usr/local/bin/featheryone-session.")

    return logs


def _cli_main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--apply":
        payload = json.loads(sys.argv[2])
        lines = apply_login_session_root(
            Path(payload.get("root_prefix") or "/"),
            str(payload["username"]),
            int(payload["uid"]),
            set_default=bool(payload.get("set_default", True)),
            autologin=bool(payload.get("autologin", False)),
        )
        for line in lines:
            print(line, flush=True)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli_main())
