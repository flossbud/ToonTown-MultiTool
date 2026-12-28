#!/usr/bin/env bash
# Build a .deb that wraps the PyInstaller Linux binary.
#
# The Python dependencies (PySide6, pynput, keyring, ...) are bundled inside
# the PyInstaller binary. The host package list next to it comes
# from scripts/check_linux_bundle.py inspecting this binary.
#
# Usage: scripts/build-deb.sh <binary-path> <version-label> [output-dir]
# Must be run from the repository root.
set -euo pipefail

BINARY="${1:?usage: build-deb.sh <binary-path> <version-label> [output-dir]}"
VERSION="${2:?usage: build-deb.sh <binary-path> <version-label> [output-dir]}"
OUTDIR="${3:-.}"

[ -f "$BINARY" ] || { echo "binary not found: $BINARY" >&2; exit 1; }

# Debian Version: field must not carry a leading 'v'; the CI 'dev' label is
# not a valid Debian version, so map it to a clearly-pre-release string.
DEB_VERSION="${VERSION#v}"
# dpkg: tilde sorts pre-release before stable; hyphen would be misread as a
# revision. The backslash before the tilde is load-bearing: bash performs
# tilde expansion on an UNESCAPED `~` in the replacement of ${var//pat/repl},
# so `${DEB_VERSION//-/~}` produced e.g. `2.3.0/home/runnera1` on CI.
DEB_VERSION="${DEB_VERSION//-/\~}"
[ "$DEB_VERSION" = "dev" ] && DEB_VERSION="0.0.0~dev"

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

install -Dm755 "$BINARY" "$STAGE/opt/toontown-multitool/ToonTownMultiTool"
mkdir -p "$STAGE/usr/bin"
ln -s /opt/toontown-multitool/ToonTownMultiTool "$STAGE/usr/bin/toontown-multitool"

install -Dm644 io.github.flossbud.ToonTownMultiTool.desktop \
    "$STAGE/usr/share/applications/io.github.flossbud.ToonTownMultiTool.desktop"

for sz in 48 64 128 256 512; do
    install -Dm644 "flatpak/icon-${sz}.png" \
        "$STAGE/usr/share/icons/hicolor/${sz}x${sz}/apps/io.github.flossbud.ToonTownMultiTool.png"
done

# glibc is a Pre-Depends: the app's own update runs `dpkg -i`, which replaces
# the installed files before it looks at Depends. On an older system it must
# refuse while the working version is still there.
read -r -a host_packages < "$(dirname "$BINARY")/linux-libraries.txt"
depends=''
for package in "${host_packages[@]}"; do
    [[ "$package" =~ ^[a-z0-9][a-z0-9.+-]+$ ]] || exit 1
    # Ubuntu 24.04 renamed ALSA and has more than one provider of the old name.
    if [ "$package" = libasound2 ]; then package='libasound2t64 | libasound2'; fi
    depends+="${depends:+, }$package"
done

mkdir -p "$STAGE/DEBIAN"
cat > "$STAGE/DEBIAN/control" <<EOF
Package: toontown-multitool
Version: ${DEB_VERSION}
Architecture: amd64
Maintainer: flossbud <flossbud27@gmail.com>
Section: games
Priority: optional
Pre-Depends: libc6 (>= 2.34)
Depends: $depends
Description: Multitoon controller for Toontown Rewritten and Corporate Clash
 Multiboxing input control: launch and drive multiple Toontown clients,
 forward keystrokes, and keep background toons active. Python and Qt are
 bundled in the binary. The desktop libraries come from your system.
EOF

OUTPUT="$OUTDIR/ToonTownMultiTool-${VERSION}.deb"
# xz is understood by every supported dpkg.
dpkg-deb --build --root-owner-group -Zxz "$STAGE" "$OUTPUT"
echo "built: $OUTPUT"
