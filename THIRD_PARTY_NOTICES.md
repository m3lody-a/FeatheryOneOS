# Third-party notices

Everything not listed here is covered by [LICENSE.md](LICENSE.md).

## Hyprland patches

The patch files under `build/patches/` (`hyprland-screenshare-ds-stale.patch`,
`hyprland-dnd-action-negotiation.patch`, `hyprland-dnd-drop-before-source.patch`) modify Hyprland
source code (https://github.com/hyprwm/Hyprland) and are distributed under Hyprland's license.

```
BSD 3-Clause License

Copyright (c) 2022-2026, vaxerski
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from
   this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## xdg-desktop-portal-hyprland patch

`build/patches/xdph-reset-dmabuf-retries-on-resize.patch` modifies xdg-desktop-portal-hyprland
source code (https://github.com/hyprwm/xdg-desktop-portal-hyprland) and is distributed under its
license.

```
BSD 3-Clause License

Copyright (c) 2023, vaxerski
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

3. Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from
   this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## Caelestia shell patches

`desktop/nexus/nexus-registry.patch` and `desktop/profile/caelestia/patches/local.diff` modify
files from the Caelestia shell (https://github.com/caelestia-dots/shell) and are distributed under
the GNU General Public License v3.0, the same license as Caelestia.

## Default wallpapers

`desktop/profile/wallpapers/featheryone-default.png` and
`desktop/profile/wallpapers/featheryone-amber.png` are original artwork created for this project
and dedicated to the public domain under CC0 1.0 Universal (CC0-1.0).

## Upstream components fetched during installation

`build/build.py` and the setup wizard download and build or install upstream projects from their
official repositories. Their code and binaries are not bundled in this repository and keep their
own licenses:

- **Hyprland** and companion `hypr*` libraries / `aquamarine` (https://github.com/hyprwm/Hyprland): BSD-3-Clause
- **Quickshell** (https://github.com/quickshell-mirror/quickshell): LGPL-3.0
- **Caelestia shell** (https://github.com/caelestia-dots/shell) and **Caelestia CLI** (https://github.com/caelestia-dots/cli): GPL-3.0
- **Waywallen** AppImage (https://github.com/waywallen/waywallen): MIT
- **libcava** (https://github.com/LukashonakV/cava): MIT
- **m3shapes** (https://github.com/soramanew/m3shapes): Apache-2.0
- **Lua 5.5** (https://www.lua.org): MIT
- **Material Symbols Rounded** font (https://github.com/google/material-design-icons): Apache-2.0
- **Rubik** font (https://github.com/googlefonts/rubik): SIL Open Font License 1.1 (OFL-1.1)
- **CaskaydiaCove Nerd Font** (https://github.com/ryanoasis/nerd-fonts): SIL Open Font License 1.1 (OFL-1.1)
