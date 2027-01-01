#!/usr/bin/env python3
"""Build a standalone Linux x86_64 ELF release binary for feathery-setup.

Output:
  dist/feathery-setup-linux-x86_64
  dist/feathery-setup-linux-x86_64.sha256

The compiled ELF binary embeds the compressed Python zipapp in read-only memory, loads it into
an anonymous kernel memfd at startup, and launches the GTK 4 UI (or CLI fallback) with no
extracted temporary files on disk. When executed outside a local git clone, the wizard fetches
the FeatheryOneOS repository automatically during installation.
"""
from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALLER_DIR = REPO_ROOT / "installer"
DIST_DIR = REPO_ROOT / "dist"
BINARY_NAME = "feathery-setup-linux-x86_64"

ZIP_MAIN = """from installer.entry import main
if __name__ == "__main__":
    raise SystemExit(main())
"""

C_TEMPLATE = r"""#define _GNU_SOURCE
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

static const unsigned char PAYLOAD[] = {
__PAYLOAD_HEX__
};
static const size_t PAYLOAD_LEN = sizeof(PAYLOAD);

int main(int argc, char **argv) {
    char self_path[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe", self_path, sizeof(self_path) - 1);
    if (n > 0) {
        self_path[n] = '\0';
        setenv("FEATHERY_SETUP_EXE", self_path, 1);
    }

    int fd = memfd_create("feathery-setup.pyz", 0);
    if (fd < 0) {
        perror("feathery-setup: memfd_create");
        return 1;
    }

    size_t off = 0;
    while (off < PAYLOAD_LEN) {
        ssize_t w = write(fd, PAYLOAD + off, PAYLOAD_LEN - off);
        if (w < 0) {
            if (errno == EINTR) continue;
            perror("feathery-setup: write");
            return 1;
        }
        off += (size_t)w;
    }
    if (lseek(fd, 0, SEEK_SET) < 0) {
        perror("feathery-setup: lseek");
        return 1;
    }

    char fd_path[64];
    snprintf(fd_path, sizeof(fd_path), "/proc/self/fd/%d", fd);

    char **py_argv = calloc((size_t)argc + 2, sizeof(char *));
    if (!py_argv) {
        perror("feathery-setup: calloc");
        return 1;
    }
    py_argv[0] = "python3";
    py_argv[1] = fd_path;
    for (int i = 1; i < argc; i++) {
        py_argv[i + 1] = argv[i];
    }
    py_argv[argc + 1] = NULL;

    execvp("python3", py_argv);
    fprintf(stderr, "feathery-setup: python3 is required to run this installer (%s)\n", strerror(errno));
    return 127;
}
"""


def build_zip_bytes() -> bytes:
    buf = io.BytesIO()
    fixed_time = (2026, 1, 1, 0, 0, 0)
    modules = [
        "__init__.py",
        "catalog.py",
        "cli.py",
        "debloat.py",
        "detect.py",
        "distro.py",
        "dm.py",
        "entry.py",
        "executor.py",
        "i18n.py",
        "packages.json",
        "ui.py",
    ]
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for name in modules:
            src = INSTALLER_DIR / name
            info = zipfile.ZipInfo(f"installer/{name}", date_time=fixed_time)
            info.external_attr = 0o644 << 16
            zf.writestr(info, src.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        main_info = zipfile.ZipInfo("__main__.py", date_time=fixed_time)
        main_info.external_attr = 0o644 << 16
        zf.writestr(main_info, ZIP_MAIN.encode("utf-8"), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return buf.getvalue()


def format_hex_array(data: bytes) -> str:
    lines: list[str] = []
    for idx in range(0, len(data), 16):
        chunk = data[idx : idx + 16]
        lines.append("    " + ", ".join(f"0x{b:02x}" for b in chunk))
    return ",\n".join(lines)


def main() -> int:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    out_bin = DIST_DIR / BINARY_NAME
    out_sha = DIST_DIR / f"{BINARY_NAME}.sha256"

    payload = build_zip_bytes()
    c_src = C_TEMPLATE.replace("__PAYLOAD_HEX__", format_hex_array(payload))

    with tempfile.TemporaryDirectory() as tmp:
        c_file = Path(tmp) / "launcher.c"
        c_file.write_text(c_src, encoding="utf-8")
        subprocess.run(
            ["gcc", "-O2", "-s", "-pie", "-fPIE", "-Wall", "-Wextra", str(c_file), "-o", str(out_bin)],
            check=True,
        )
    os.chmod(out_bin, 0o755)

    digest = hashlib.sha256(out_bin.read_bytes()).hexdigest()
    out_sha.write_text(f"{digest}  {BINARY_NAME}\n", encoding="utf-8")
    print(f"Built {out_bin} ({out_bin.stat().st_size} bytes)")
    print(f"SHA256: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
