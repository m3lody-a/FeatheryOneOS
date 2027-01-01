#!/usr/bin/env python3
"""build.py: reproducible build of Hyprland, Quickshell, Caelestia, and Waywallen.

Source of truth: versions.lock (exact commit, flags, patches, and check of each
component) + patches/. Git clones and downloaded tarballs/AppImages are cached in
${FEATHERY_BUILD_DIR:-${XDG_CACHE_HOME:-~/.cache}/featheryone/build}. Builds run in
clean worktrees under .worktrees/<name>-<commit> with patches applied from files.

  verify [--summary] [NAMES...]  compare lock, clones, and installed state
  plan [NAMES...]                show the commands the build would run
  build [NAMES...] [--all] [--install | --destdir DIR] [--skip-installed]
        [--no-snapshot] [--jobs N]
  lock-refresh NAMES...          update lock commit/tag from local clones
  clean [NAMES...]               delete build worktrees
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tarfile
import tempfile

SCRIPT_DIR = Path(__file__).resolve().parent
LOCK = SCRIPT_DIR / "versions.lock"
PATCHES = SCRIPT_DIR / "patches"


def _invoking_user() -> pwd.struct_passwd | None:
    """When running as root via sudo/pkexec, return the original user's passwd entry."""
    if os.geteuid() != 0:
        return None
    ident = os.environ.get("SUDO_USER") or os.environ.get("PKEXEC_UID")
    if not ident:
        return None
    try:
        pw = pwd.getpwuid(int(ident)) if ident.isdigit() else pwd.getpwnam(ident)
    except (KeyError, ValueError):
        return None
    return pw if pw.pw_uid != 0 else None


def _effective_home() -> Path:
    pw = _invoking_user()
    if pw is not None:
        return Path(pw.pw_dir)
    env_home = os.environ.get("HOME")
    if env_home:
        return Path(env_home).expanduser()
    return Path.home()


def _default_work_base() -> Path:
    override = os.environ.get("FEATHERY_BUILD_DIR")
    if override:
        return Path(override).expanduser()
    home = _effective_home()
    env_cache = os.environ.get("XDG_CACHE_HOME")
    cache_home = Path(env_cache) if (env_cache and _invoking_user() is None) else (home / ".cache")
    return cache_home / "featheryone" / "build"


WORK_BASE = _default_work_base()
WORKTREES = WORK_BASE / ".worktrees"
SNAPSHOT = "/usr/local/bin/featheryone-snapshot"
ENV = dict(os.environ)
LOCAL_BIN = str(_effective_home() / ".local/bin")
for var, val in (
    ("PKG_CONFIG_PATH", "/usr/local/lib64/pkgconfig:/usr/local/lib/pkgconfig:/usr/local/share/pkgconfig"),
    ("CMAKE_PREFIX_PATH", "/usr/local:/usr/local/lib64/cmake:/usr/local/lib64"),
    ("LD_LIBRARY_PATH", "/usr/local/lib64:/usr/local/lib"),
    ("PATH", f"/usr/local/bin:{LOCAL_BIN}"),
):
    ENV[var] = val + (":" + ENV[var] if ENV.get(var) else "")

# Hyprland 0.57.2 uses C++26 features requiring libstdc++ from GCC >= 16.
# On Ubuntu 26.04 default g++ is 15 while gcc-16/g++-16 are available in official repos.
if "CXX" not in ENV and shutil.which("g++-16"):
    _gpp_ver = subprocess.run(["g++", "-dumpfullversion", "-dumpversion"], capture_output=True, text=True, check=False)
    try:
        _major = int((_gpp_ver.stdout.strip().split(".") or ["0"])[0])
    except ValueError:
        _major = 0
    if _major < 16:
        ENV["CXX"] = shutil.which("g++-16") or "g++-16"
        if "CC" not in ENV and shutil.which("gcc-16"):
            ENV["CC"] = shutil.which("gcc-16") or "gcc-16"


def _query_qt6(prop: str, fallbacks: tuple[str, ...]) -> str:
    tools = (
        "qtpaths6",
        "qtpaths-qt6",
        "/usr/lib/qt6/bin/qtpaths",
        "/usr/lib64/qt6/bin/qtpaths",
        "qmake6",
        "/usr/lib/qt6/bin/qmake6",
        "/usr/lib64/qt6/bin/qmake6",
    )
    for tool in tools:
        exe = tool if tool.startswith("/") and Path(tool).is_file() else shutil.which(tool)
        if exe:
            cmd = [exe, "--query", prop] if "qtpaths" in Path(exe).name else [exe, "-query", prop]
            res = subprocess.run(cmd, capture_output=True, text=True, check=False, env=ENV)
            if res.returncode == 0 and res.stdout.strip():
                val = res.stdout.strip().splitlines()[0].strip()
                if val.startswith(f"{prop}:"):
                    val = val.split(":", 1)[1].strip()
                if val.startswith("/"):
                    return val
    for cand in fallbacks:
        if Path(cand).exists():
            return cand
    return fallbacks[0]


def detect_qt6_dirs() -> tuple[str, str]:
    qml = _query_qt6(
        "QT_INSTALL_QML",
        ("/usr/lib64/qt6/qml", "/usr/lib/x86_64-linux-gnu/qt6/qml", "/usr/lib/qt6/qml"),
    )
    libs = _query_qt6(
        "QT_INSTALL_LIBS",
        ("/usr/lib64", "/usr/lib/x86_64-linux-gnu", "/usr/lib"),
    )
    return qml, libs


def _expand_placeholders(text: str, qml_dir: str, lib_dir: str) -> str:
    return (
        text.replace("__QT6_QMLDIR__", qml_dir)
        .replace("__QT6_QMLDIR_REL__", qml_dir.lstrip("/"))
        .replace("__QT6_LIBDIR__", lib_dir)
        .replace("__QT6_LIBDIR_REL__", lib_dir.lstrip("/"))
    )


def _expand_component(c: dict) -> dict:
    qml_dir, lib_dir = detect_qt6_dirs()
    out = dict(c)
    out["args"] = [_expand_placeholders(a, qml_dir, lib_dir) for a in c.get("args", [])]
    chk = c.get("check")
    if isinstance(chk, dict):
        new_chk = dict(chk)
        if "path" in new_chk:
            new_chk["path"] = _expand_placeholders(new_chk["path"], qml_dir, lib_dir)
        out["check"] = new_chk
    return out


def resolve_patch_path(patch_spec: str) -> Path:
    if "/" in patch_spec:
        return (SCRIPT_DIR / patch_spec).resolve()
    return PATCHES / patch_spec


def load_lock() -> dict:
    return json.loads(LOCK.read_text(encoding="utf-8"))


def save_lock(lock: dict) -> None:
    tmp = LOCK.with_suffix(".tmp")
    tmp.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(LOCK)


def sh(cmd, cwd=None, check=True, capture=False, env=None) -> subprocess.CompletedProcess:
    if not capture:
        print("  $", " ".join(map(str, cmd)), flush=True)
    return subprocess.run(
        list(map(str, cmd)),
        cwd=cwd,
        check=check,
        text=True,
        env=env or ENV,
        capture_output=capture,
    )


def git(repo: Path, *args, check=False) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)} in {repo}: {r.stderr.strip()}")
    return r.stdout.strip()


def select(lock: dict, names: list[str], *, include_all: bool = False) -> list[dict]:
    comps = [_expand_component(c) for c in lock["components"]]
    if not names:
        if include_all:
            return [c for c in comps if c.get("status") not in ("cloned-only", "managed")]
        return comps
    by = {c["name"]: c for c in comps}
    missing = [n for n in names if n not in by]
    if missing:
        raise SystemExit(f"component(s) not in the lock: {', '.join(missing)}")
    return [c for c in comps if c["name"] in names]


def _chown_to_invoking_user(path: Path) -> None:
    """Restore ownership of files created inside a user's HOME when build.py ran as root."""
    pw = _invoking_user()
    if pw is None or not path.exists():
        return
    try:
        home_real = Path(pw.pw_dir).resolve()
        path_real = path.resolve()
        if path_real != home_real and home_real not in path_real.parents:
            return
    except OSError:
        return
    uid, gid = pw.pw_uid, pw.pw_gid
    for root, dirs, files in os.walk(path, followlinks=False):
        try:
            os.lchown(root, uid, gid)
        except OSError:
            pass
        for name in dirs:
            try:
                os.lchown(os.path.join(root, name), uid, gid)
            except OSError:
                pass
        for name in files:
            try:
                os.lchown(os.path.join(root, name), uid, gid)
            except OSError:
                pass


def _sudo_prefix() -> list[str]:
    if os.geteuid() == 0:
        return []
    preserve = "--preserve-env=PKG_CONFIG_PATH,CMAKE_PREFIX_PATH,LD_LIBRARY_PATH,PATH,DESTDIR"
    if subprocess.run(["sudo", "-n", "true"], capture_output=True, check=False).returncode == 0:
        return ["sudo", "-n", preserve]
    return ["sudo", preserve]


def patch_files(patch: Path) -> set[str]:
    return {
        line[6:].strip()
        for line in patch.read_text(errors="replace").splitlines()
        if line.startswith("+++ b/")
    }


def stack_applied(repo: Path, stack: list[str]) -> dict[str, bool]:
    result = dict.fromkeys(stack, False)
    index = repo / ".git" / "build-py-verify.index"
    env = dict(os.environ, GIT_INDEX_FILE=str(index))
    try:
        if subprocess.run(["git", "-C", str(repo), "read-tree", "HEAD"], env=env, capture_output=True).returncode != 0:
            return result
        for p in stack:
            pp = resolve_patch_path(p)
            if subprocess.run(["git", "-C", str(repo), "apply", "--cached", str(pp)], env=env, capture_output=True).returncode != 0:
                break
            result[p] = True
        for p in stack:
            pp = resolve_patch_path(p)
            for f in patch_files(pp) if result[p] else ():
                want = subprocess.run(
                    ["git", "-C", str(repo), "ls-files", "-s", "--", f],
                    env=env,
                    capture_output=True,
                    text=True,
                ).stdout.split()
                path = repo / f
                have = (
                    subprocess.run(
                        ["git", "-C", str(repo), "hash-object", "--", f],
                        cwd=repo,
                        capture_output=True,
                        text=True,
                    ).stdout.strip()
                    if path.is_file()
                    else ""
                )
                if (want[1] if len(want) > 1 else "") != have:
                    result[p] = False
    finally:
        index.unlink(missing_ok=True)
    return result


# ------------------------------------------------------------------ verify

def check_installed(c: dict) -> tuple[bool, str]:
    chk = c.get("check") or {}
    if "pkgconfig" in chk:
        if "min_version" in chk:
            r = subprocess.run(
                ["pkg-config", f"--atleast-version={chk['min_version']}", chk["pkgconfig"]],
                capture_output=True,
                text=True,
                env=ENV,
            )
            mod = subprocess.run(
                ["pkg-config", "--modversion", chk["pkgconfig"]],
                capture_output=True,
                text=True,
                env=ENV,
            ).stdout.strip() or "missing"
            return r.returncode == 0, f"pkg-config {chk['pkgconfig']} = {mod} (min {chk['min_version']})"
        local_pc_env = dict(ENV)
        local_pc_env["PKG_CONFIG_LIBDIR"] = "/usr/local/lib64/pkgconfig:/usr/local/lib/pkgconfig:/usr/local/share/pkgconfig"
        local_pc_env["PKG_CONFIG_PATH"] = ""
        r = subprocess.run(["pkg-config", "--modversion", chk["pkgconfig"]], capture_output=True, text=True, env=local_pc_env)
        got = r.stdout.strip() or "missing"
        return got == chk["version"], f"pkg-config {chk['pkgconfig']} = {got} (expected {chk['version']})"
    if "command" in chk:
        run_env = dict(ENV)
        if not Path("/dev/fuse").exists():
            run_env["APPIMAGE_EXTRACT_AND_RUN"] = "1"
        try:
            out = subprocess.run(chk["command"], capture_output=True, text=True, timeout=20, env=run_env)
            text = (out.stdout + out.stderr).strip()
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, f"{chk['command'][0]}: {e}"
        ok = chk["expect"] in text
        return ok, f"{chk['command'][0]} {'contains' if ok else 'does NOT contain'} {chk['expect'][:16]}"
    if "path" in chk:
        ok = Path(chk["path"]).exists()
        return ok, f"{chk['path']} {'exists' if ok else 'does NOT exist'}"
    return True, "no check"


def verify_one(c: dict) -> tuple[list[str], list[str], list[str]]:
    ok, warn, err = [], [], []
    if c.get("status") == "managed":
        ok.append(f"managed by {c.get('managed_by', '?')}")
        return ok, warn, err
    if c.get("status") == "cloned-only":
        warn.append("optional component, not installed by default")
        return ok, warn, err
    for p in c.get("patches", []):
        if not resolve_patch_path(p).is_file():
            err.append(f"missing patch: {p}")
    if c["source"] == "git":
        repo = WORK_BASE / c["dir"]
        if not (repo / ".git").exists():
            warn.append(f"missing clone ({c['dir']}): the build clones from {c['url']}")
        else:
            head = git(repo, "rev-parse", "HEAD")
            (ok if head == c["commit"] else warn).append(
                f"clone at {head[:10]}" + ("" if head == c["commit"] else f" (lock {c['commit'][:10]})")
            )
    elif c["source"] in ("tarball", "appimage"):
        f = WORK_BASE / c["file"]
        if f.exists():
            digest = hashlib.sha256(f.read_bytes()).hexdigest()
            (ok if digest == c["sha256"] else err).append(
                f"file sha256 {'matches' if digest == c['sha256'] else 'DIFFERENT'}"
            )
        else:
            warn.append(f"missing cache file: the build downloads it from {c['url']}")
    good, msg = check_installed(c)
    (ok if good else err).append("installed: " + msg)
    return ok, warn, err


def cmd_verify(names: list[str], summary: bool) -> int:
    lock = load_lock()
    total = {"ok": 0, "warn": 0, "err": 0}
    for c in select(lock, names):
        ok, warn, err = verify_one(c)
        state = "ERROR" if err else ("warning" if warn else "ok")
        total["err" if err else "warn" if warn else "ok"] += 1
        if not summary:
            print(f"{c['name']:<28} {state}")
            for x in err:
                print(f"    ERROR {x}")
            for x in warn:
                print(f"    ! {x}")
            for x in ok:
                print(f"    - {x}")
    print(f"{total['ok']} ok, {total['warn']} with warnings, {total['err']} with errors (lock {lock.get('updated', '?')})")
    return 1 if total["err"] else 0


# ------------------------------------------------------------------ build

def worktree_for(c: dict) -> Path:
    ident = c.get("commit", c.get("sha256", "x"))[:10]
    return WORKTREES / f"{c['name']}-{ident}"


def prepare_source(c: dict) -> Path:
    WORK_BASE.mkdir(parents=True, exist_ok=True)
    wt = worktree_for(c)
    if c["source"] == "git":
        repo = WORK_BASE / c["dir"]
        if not (repo / ".git").exists():
            sh(["git", "clone", "--quiet", c["url"], repo])
        if not git(repo, "cat-file", "-t", c["commit"]):
            sh(["git", "-C", repo, "fetch", "--tags", "--quiet", "origin"])
        if wt.exists():
            sh(["git", "-C", wt, "checkout", "--quiet", "--detach", c["commit"]])
            sh(["git", "-C", wt, "reset", "--quiet", "--hard"])
            sh(["git", "-C", wt, "clean", "-ffdxq"])
        else:
            WORKTREES.mkdir(parents=True, exist_ok=True)
            sh(["git", "-C", repo, "worktree", "add", "--quiet", "--detach", wt, c["commit"]])
        if c.get("submodules"):
            sh(["git", "-C", wt, "submodule", "update", "--init", "--recursive", "--quiet"])
        for p in c.get("patches", []):
            sh(["git", "-C", wt, "apply", "--whitespace=nowarn", resolve_patch_path(p)])
        extra_dir = c.get("extra_files_dir")
        if extra_dir:
            src_extra = (SCRIPT_DIR / extra_dir).resolve()
            if src_extra.is_dir():
                shutil.copytree(src_extra, wt, dirs_exist_ok=True)
    elif c["source"] == "tarball":
        f = WORK_BASE / c["file"]
        if not f.exists():
            sh(["curl", "-fsSL", "-o", f, c["url"]])
        if hashlib.sha256(f.read_bytes()).hexdigest() != c["sha256"]:
            raise SystemExit(f"sha256 of tarball {f.name} does not match the lock")
        if wt.exists():
            shutil.rmtree(wt)
        WORKTREES.mkdir(parents=True, exist_ok=True)
        with tarfile.open(f) as t:
            t.extractall(WORKTREES, filter="data")
        (WORKTREES / c["tar_dir"]).rename(wt)
    elif c["source"] == "appimage":
        f = WORK_BASE / c["file"]
        if not f.exists():
            sh(["curl", "-fsSL", "-o", f, c["url"]])
        if hashlib.sha256(f.read_bytes()).hexdigest() != c["sha256"]:
            raise SystemExit(f"sha256 of AppImage {f.name} does not match the lock")
        return f
    else:
        raise SystemExit(f"unknown source type: {c['source']}")
    return wt


def steps(c: dict, wt: Path, jobs: int, destdir: str | None, install: bool) -> list[tuple[list, dict]]:
    """List of (command, options); options: {'sudo': bool, 'env': {...}, 'stdin': str}."""
    b = wt / "_build"
    sudo = install and not destdir
    out: list[tuple[list, dict]] = []
    btype = c["build"]
    if btype == "cmake":
        cmake_args = list(c["args"])
        if any(a == "-DCMAKE_INSTALL_PREFIX=/usr/local" for a in cmake_args):
            if not any(a.startswith("-DCMAKE_INSTALL_RPATH=") for a in cmake_args):
                cmake_args.append("-DCMAKE_INSTALL_RPATH=/usr/local/lib64:/usr/local/lib")
            if not any(a.startswith("-DCMAKE_INSTALL_RPATH_USE_LINK_PATH=") for a in cmake_args):
                cmake_args.append("-DCMAKE_INSTALL_RPATH_USE_LINK_PATH=TRUE")
        out.append((["cmake", "-S", wt, "-B", b, "-G", "Ninja", *cmake_args], {}))
        out.append((["cmake", "--build", b, "--parallel", str(jobs)], {}))
        if destdir or install:
            out.append((["cmake", "--install", b], {"sudo": sudo, "env": {"DESTDIR": destdir} if destdir else {}}))
    elif btype == "meson":
        comp_env = dict(c.get("env") or {})
        out.append((["meson", "setup", b, wt, *c["args"]], {"env": comp_env}))
        out.append((["meson", "compile", "-C", b, "-j", str(jobs)], {"env": comp_env}))
        if destdir or install:
            out.append((["meson", "install", "-C", b] + (["--destdir", destdir] if destdir else []), {"sudo": sudo}))
    elif btype == "lua-make":
        out.append((["make", "-C", wt, f"-j{jobs}", "linux", "MYCFLAGS=-fPIC"], {}))
        if destdir or install:
            top = (destdir or "") + "/usr/local"
            out.append((["make", "-C", wt, "install", f"INSTALL_TOP={top}", f"INSTALL_LIB={top}/lib64"], {"sudo": sudo}))
            out.append(
                (
                    ["install", "-D", "-m644", "/dev/stdin", f"{top}/lib64/pkgconfig/lua5.5.pc"],
                    {"sudo": sudo, "stdin": c["pc_file"]},
                )
            )
    elif btype == "pipx":
        if install and not destdir:
            pw = _invoking_user()
            if pw is not None:
                user_path = f"/usr/local/bin:{pw.pw_dir}/.local/bin:{ENV.get('PATH', '/usr/bin:/bin')}"
                if shutil.which("runuser"):
                    out.append(
                        (
                            [
                                "runuser",
                                "-u",
                                pw.pw_name,
                                "--",
                                "env",
                                f"HOME={pw.pw_dir}",
                                f"PATH={user_path}",
                                "pipx",
                                "install",
                                "--force",
                                str(wt),
                            ],
                            {"sudo": False, "chown_wt": True},
                        )
                    )
                else:
                    out.append((["sudo", "-u", pw.pw_name, "-H", "pipx", "install", "--force", str(wt)], {"sudo": False, "chown_wt": True}))
            else:
                out.append((["pipx", "install", "--force", str(wt)], {"sudo": False}))
    elif btype == "appimage":
        if destdir or install:
            prefix = destdir or ""
            inst_dir = prefix + c.get("install_dir", "/opt/waywallen")
            target_bin = f"{inst_dir}/waywallen.AppImage"
            link_path = prefix + c.get("symlink", "/usr/local/bin/waywallen")
            appimage_path = c.get("install_dir", "/opt/waywallen") + "/waywallen.AppImage"
            wrapper = (
                "#!/bin/sh\n"
                "export DISABLE_OBS_VKCAPTURE=1\n"
                "if [ ! -e /dev/fuse ]; then\n"
                "    export APPIMAGE_EXTRACT_AND_RUN=1\n"
                "fi\n"
                f'exec "{appimage_path}" "$@"\n'
            )
            out.append((["install", "-D", "-m755", str(wt), target_bin], {"sudo": sudo}))
            out.append((["rm", "-f", link_path], {"sudo": sudo}))
            out.append((["install", "-D", "-m755", "/dev/stdin", link_path], {"sudo": sudo, "stdin": wrapper}))
    else:
        raise SystemExit(f"unknown build type: {btype}")
    return out


def run_step(cmd: list, opt: dict, cwd: Path | None) -> None:
    env = dict(ENV, **opt.get("env", {}))
    full = list(map(str, cmd))
    if opt.get("sudo"):
        full = _sudo_prefix() + full
    print("  $", " ".join(full), flush=True)
    subprocess.run(full, cwd=cwd, check=True, text=True, env=env, input=opt.get("stdin"))


def ensure_local_system_integration(destdir: str | None = None) -> None:
    """Ensure ld.so.conf.d sees /usr/local/lib64 and install the FeatheryOne Wayland session."""
    sudo = not destdir
    prefix = destdir or ""
    ld_conf = f"{prefix}/etc/ld.so.conf.d/featheryone-local.conf"
    run_step(
        ["install", "-D", "-m644", "/dev/stdin", ld_conf],
        {"sudo": sudo, "stdin": "/usr/local/lib64\n/usr/local/lib\n"},
        None,
    )
    if not destdir:
        run_step(["ldconfig"], {"sudo": True}, None)

    exec_bin = "/usr/local/bin/start-hyprland" if Path("/usr/local/bin/start-hyprland").exists() else "/usr/local/bin/Hyprland"
    session_wrapper = (
        "#!/bin/sh\n"
        'export PATH="/usr/local/bin:$HOME/.local/bin:$PATH"\n'
        "export FEATHERYONE_SESSION=1\n"
        "if command -v systemctl >/dev/null 2>&1; then\n"
        '    systemctl --user set-environment FEATHERYONE_SESSION=1 PATH="$PATH" >/dev/null 2>&1 || true\n'
        "fi\n"
        f'"{exec_bin}" "$@"\n'
        "rc=$?\n"
        "if command -v systemctl >/dev/null 2>&1; then\n"
        "    systemctl --user unset-environment FEATHERYONE_SESSION >/dev/null 2>&1 || true\n"
        "fi\n"
        "exit $rc\n"
    )
    wrapper_path = f"{prefix}/usr/local/bin/featheryone-session"
    run_step(
        ["install", "-D", "-m755", "/dev/stdin", wrapper_path],
        {"sudo": sudo, "stdin": session_wrapper},
        None,
    )
    session_entry = (
        "[Desktop Entry]\n"
        "Name=FeatheryOne (Hyprland)\n"
        "Comment=FeatheryOne desktop session on Hyprland\n"
        "Exec=/usr/local/bin/featheryone-session\n"
        "Type=Application\n"
        "DesktopNames=Hyprland\n"
        "Keywords=tiling;wayland;compositor;\n"
    )
    session_path = f"{prefix}/usr/share/wayland-sessions/featheryone.desktop"
    run_step(
        ["install", "-D", "-m644", "/dev/stdin", session_path],
        {"sudo": sudo, "stdin": session_entry},
        None,
    )
    _integrate_waywallen_desktop(destdir=destdir)


def _integrate_waywallen_desktop(destdir: str | None = None) -> None:
    """Install Waywallen wrapper, official icon, and .desktop launcher entry from AppImage."""
    sudo = not destdir
    prefix = destdir or ""
    appimage = Path(f"{prefix}/opt/waywallen/waywallen.AppImage")
    if not appimage.is_file():
        return

    link_path = f"{prefix}/usr/local/bin/waywallen"
    wrapper = (
        "#!/bin/sh\n"
        "export DISABLE_OBS_VKCAPTURE=1\n"
        "if [ ! -e /dev/fuse ]; then\n"
        "    export APPIMAGE_EXTRACT_AND_RUN=1\n"
        "fi\n"
        'exec "/opt/waywallen/waywallen.AppImage" "$@"\n'
    )
    run_step(["rm", "-f", link_path], {"sudo": sudo}, None)
    run_step(["install", "-D", "-m755", "/dev/stdin", link_path], {"sudo": sudo, "stdin": wrapper}, None)

    ww_icon_dst = f"{prefix}/usr/share/icons/hicolor/scalable/apps/org.waywallen.waywallen.svg"
    ww_desk_dst = f"{prefix}/usr/share/applications/org.waywallen.waywallen.desktop"

    extracted_icon: Path | None = None
    desktop_text = ""
    with tempfile.TemporaryDirectory(prefix="feathery-waywallen-") as tmpd:
        ext_env = dict(ENV, APPIMAGE_EXTRACT_AND_RUN="1")
        subprocess.run(
            [str(appimage), "--appimage-extract", "usr/share/icons/hicolor/scalable/apps/org.waywallen.waywallen.svg"],
            cwd=tmpd,
            env=ext_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        subprocess.run(
            [str(appimage), "--appimage-extract", "usr/share/applications/org.waywallen.waywallen.desktop"],
            cwd=tmpd,
            env=ext_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        cand_icon = Path(tmpd) / "squashfs-root/usr/share/icons/hicolor/scalable/apps/org.waywallen.waywallen.svg"
        if cand_icon.is_file():
            extracted_icon = cand_icon
            run_step(["install", "-D", "-m644", str(extracted_icon), ww_icon_dst], {"sudo": sudo}, None)
        cand_desk = Path(tmpd) / "squashfs-root/usr/share/applications/org.waywallen.waywallen.desktop"
        if cand_desk.is_file():
            desktop_text = cand_desk.read_text(encoding="utf-8", errors="replace")

    if extracted_icon is None and not Path(ww_icon_dst).is_file():
        logo_svg = SCRIPT_DIR.parent / "desktop/branding/featheryone-logo.svg"
        if logo_svg.is_file():
            run_step(["install", "-D", "-m644", str(logo_svg), ww_icon_dst], {"sudo": sudo}, None)

    if not desktop_text:
        desktop_text = (
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Waywallen\n"
            "GenericName=Wallpaper Manager for Linux\n"
            "GenericName[pt_BR]=Gerenciador de papeis de parede para Linux\n"
            "Comment=Wallpaper Manager for Linux\n"
            "Exec=/usr/local/bin/waywallen\n"
            "Icon=org.waywallen.waywallen\n"
            "Terminal=false\n"
            "Categories=Graphics;\n"
            "Keywords=wallpaper;pipewire;vulkan;\n"
            "StartupNotify=true\n"
            "StartupWMClass=org.waywallen.waywallen\n"
        )
    else:
        lines = [
            "Exec=/usr/local/bin/waywallen" if ln.startswith("Exec=") else ln
            for ln in desktop_text.splitlines()
        ]
        desktop_text = "\n".join(lines) + "\n"

    run_step(["install", "-D", "-m644", "/dev/stdin", ww_desk_dst], {"sudo": sudo, "stdin": desktop_text}, None)
    if not destdir and shutil.which("gtk-update-icon-cache"):
        subprocess.run(
            [*_sudo_prefix(), "gtk-update-icon-cache", "-f", "-t", "/usr/share/icons/hicolor"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )


def _sync_user_shell_config(c: dict) -> None:
    sync_dst = c.get("sync_user_config")
    if not sync_dst:
        return
    src = Path("/etc/xdg/quickshell/caelestia")
    if sync_dst.startswith("~/"):
        dst = _effective_home() / sync_dst[2:]
    else:
        dst = Path(sync_dst).expanduser()
    if not src.is_dir():
        return
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and not dst.is_symlink():
        shutil.copytree(src, dst, dirs_exist_ok=True)
    elif not dst.exists():
        shutil.copytree(src, dst)
    _chown_to_invoking_user(dst)
    print(f"  synced patched shell config -> {dst}", flush=True)


def cmd_plan(names: list[str], include_all: bool = False) -> int:
    for c in select(load_lock(), names, include_all=include_all):
        if c.get("status") in ("managed", "cloned-only"):
            print(f"{c['name']}: outside default build ({c.get('status')})")
            continue
        wt = worktree_for(c) if c["source"] != "appimage" else (WORK_BASE / c["file"])
        print(f"{c['name']} {c.get('ref', '')} {c.get('commit', c.get('sha256', ''))[:10]}")
        if c.get("patches"):
            print("  patches:", ", ".join(c["patches"]))
        for cmd, opt in steps(c, wt, min(os.cpu_count() or 4, 12), None, True):
            print("  " + ("sudo " if opt.get("sudo") else "") + " ".join(map(str, cmd)))
    return 0


def cmd_build(
    names: list[str],
    *,
    include_all: bool,
    install: bool,
    destdir: str | None,
    jobs: int,
    skip_installed: bool,
    no_snapshot: bool,
) -> int:
    if not names and not include_all:
        raise SystemExit("name the components to build, or pass --all")
    if install and destdir:
        raise SystemExit("use --install OR --destdir")
    lock = load_lock()
    todo = [
        c
        for c in select(lock, names, include_all=include_all)
        if c.get("status") not in ("managed", "cloned-only")
    ]
    if install and not no_snapshot and Path(SNAPSHOT).is_file():
        label = " ".join(f"{c['name']}@{c.get('ref', '?')}" for c in todo[:4])
        r = subprocess.run([*_sudo_prefix(), SNAPSHOT, "create", "pre-build", label], check=False)
        if r.returncode:
            print("warning: pre-build snapshot skipped (Timeshift not configured)", flush=True)

    if install:
        ensure_local_system_integration(destdir=None)

    try:
        for c in todo:
            if skip_installed and install:
                already, msg = check_installed(c)
                if already:
                    print(f"\n######## {c['name']} {c.get('ref', '')} (already satisfied: {msg}, skipping)", flush=True)
                    _sync_user_shell_config(c)
                    continue
            print(f"\n######## {c['name']} {c.get('ref', '')}", flush=True)
            wt = prepare_source(c)
            cwd = wt if wt.is_dir() else WORK_BASE
            for cmd, opt in steps(c, wt, jobs, destdir, install):
                if opt.get("chown_wt"):
                    _chown_to_invoking_user(wt)
                run_step(cmd, opt, cwd)
            if install:
                if c["build"] in ("cmake", "meson", "lua-make"):
                    run_step(["ldconfig"], {"sudo": True}, None)
                _sync_user_shell_config(c)
                ok, msg = check_installed(c)
                print(f"  check: {'ok' if ok else 'FAILED'}: {msg}", flush=True)
                if not ok:
                    raise SystemExit(f"Verification failed after building {c['name']}: {msg}")

        if install:
            ensure_local_system_integration(destdir=None)
            print("\nDone.", flush=True)
    finally:
        _chown_to_invoking_user(WORK_BASE)
    return 0


def cmd_lock_refresh(names: list[str]) -> int:
    lock = load_lock()
    for c in select(lock, names):
        if c["source"] != "git":
            print(f"{c['name']}: {c['source']}, edit url/sha256 by hand")
            continue
        repo = WORK_BASE / c["dir"]
        new = git(repo, "rev-parse", "HEAD", check=True)
        ref = git(repo, "describe", "--tags", "--exact-match") or git(repo, "describe", "--tags") or new[:10]
        print(f"{c['name']}: {c['commit'][:10]} -> {new[:10]} ({ref})")
        c["commit"], c["ref"] = new, ref
    from datetime import date

    lock["updated"] = date.today().isoformat()
    save_lock(lock)
    print("remember to review args, patches and the 'check' entry of the changed components")
    return 0


def cmd_clean(names: list[str]) -> int:
    if not WORKTREES.exists():
        return 0
    lock = load_lock()
    by = {c["name"]: c for c in lock["components"]}
    for wt in sorted(WORKTREES.iterdir()):
        name = wt.name.rsplit("-", 1)[0]
        if names and name not in names:
            continue
        c = by.get(name)
        if c and c["source"] == "git" and (WORK_BASE / c["dir"] / ".git").exists():
            subprocess.run(["git", "-C", str(WORK_BASE / c["dir"]), "worktree", "remove", "--force", str(wt)], check=False)
        if wt.exists():
            shutil.rmtree(wt)
        print(f"removed {wt.name}")
    for c in lock["components"]:
        if c["source"] == "git" and (WORK_BASE / c["dir"] / ".git").exists():
            subprocess.run(["git", "-C", str(WORK_BASE / c["dir"]), "worktree", "prune"], check=False)
    return 0


def _default_jobs() -> int:
    env_jobs = os.environ.get("FEATHERY_BUILD_JOBS")
    if env_jobs and env_jobs.isdigit() and int(env_jobs) > 0:
        return int(env_jobs)
    cpus = os.cpu_count() or 4
    try:
        cpu_max = Path("/sys/fs/cgroup/cpu.max").read_text().strip().split()
        if len(cpu_max) == 2 and cpu_max[0] != "max" and int(cpu_max[1]) > 0:
            cpus = min(cpus, max(1, int(cpu_max[0]) // int(cpu_max[1])))
    except (OSError, ValueError):
        pass
    mem_gib = 16.0
    try:
        raw = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if raw.isdigit():
            mem_gib = min(mem_gib, int(raw) / (1024 ** 3))
    except OSError:
        pass
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                kb = int(line.split()[1])
                mem_gib = min(mem_gib, kb / (1024 ** 2))
                break
    except (OSError, ValueError):
        pass
    mem_cap = max(1, int(mem_gib / 1.15))
    return max(1, min(cpus, mem_cap, 10))


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True)
    ap = argparse.ArgumentParser(
        prog="build.py",
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify")
    v.add_argument("names", nargs="*")
    v.add_argument("--summary", action="store_true")

    p = sub.add_parser("plan")
    p.add_argument("names", nargs="*")
    p.add_argument("--all", action="store_true")

    b = sub.add_parser("build")
    b.add_argument("names", nargs="*")
    b.add_argument("--all", action="store_true")
    b.add_argument("--install", action="store_true")
    b.add_argument("--destdir")
    b.add_argument("--skip-installed", action="store_true")
    b.add_argument("--no-snapshot", action="store_true")
    b.add_argument("--jobs", type=int, default=_default_jobs())

    r = sub.add_parser("lock-refresh")
    r.add_argument("names", nargs="+")

    k = sub.add_parser("clean")
    k.add_argument("names", nargs="*")

    a = ap.parse_args()
    if a.cmd == "verify":
        return cmd_verify(a.names, a.summary)
    if a.cmd == "plan":
        return cmd_plan(a.names, include_all=a.all)
    if a.cmd == "build":
        return cmd_build(
            a.names,
            include_all=a.all,
            install=a.install,
            destdir=os.path.abspath(a.destdir) if a.destdir else None,
            jobs=a.jobs,
            skip_installed=a.skip_installed,
            no_snapshot=a.no_snapshot,
        )
    if a.cmd == "clean":
        return cmd_clean(a.names)
    return cmd_lock_refresh(a.names)


if __name__ == "__main__":
    raise SystemExit(main())
