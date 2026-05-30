#!/usr/bin/env bash
# Build the linuxptp4avb .deb using debhelper. Run on a Debian/Ubuntu host
# (or inside `podman run --rm -it -v "$PWD:/work" -w /work debian:trixie bash`
# after installing build-essential debhelper devscripts lintian inside).
set -euo pipefail

cd "$(dirname "$0")"

dpkg-buildpackage -us -uc -b

mkdir -p deb-output
mv ../linuxptp4avb_*.deb \
   ../linuxptp4avb_*.buildinfo \
   ../linuxptp4avb_*.changes \
   deb-output/ 2>/dev/null || true

ls deb-output/linuxptp4avb_*.deb
