#!/usr/bin/env bash
# Build the statusbar variant of Debian's linuxptp package.
#
# It is Debian's own source package with the patches of linuxptp/patches
# added as debian/patches, a local version (4.2-1 becomes 4.2-1+statusbar1)
# and one more control field: Provides: linuxptp-statusbar (= 1). The binary
# package is still named linuxptp, so it stands in for Debian's wherever
# that one is depended on, and the linuxptp4avb profile, which sets options
# only this variant knows, depends on linuxptp-statusbar.
#
# Run on a Debian host or in the builder container (scripts/container-build.sh
# does). The Debian source package is taken from LINUXPTP_SOURCE_DIR when its
# .dsc is there, and fetched with apt-get source otherwise, which needs a
# deb-src entry in the host's apt sources.
#
# usage: linuxptp/build.sh [output directory]      (default: ./deb-output)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TREE="$(dirname "$HERE")"
OUT="${1:-$TREE/deb-output}"

# shellcheck source=linuxptp/variant.conf
. "$HERE/variant.conf"
VERSION="$DEBIAN_LINUXPTP+statusbar$VARIANT"
SOURCE_DIR="${LINUXPTP_SOURCE_DIR:-/usr/src/linuxptp-debian}"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cd "$WORK"

DSC="$SOURCE_DIR/linuxptp_$DEBIAN_LINUXPTP.dsc"
if [ ! -f "$DSC" ]; then
  echo "=== fetching Debian's linuxptp $DEBIAN_LINUXPTP source ==="
  mkdir fetched
  (cd fetched && apt-get source --download-only "linuxptp=$DEBIAN_LINUXPTP")
  DSC="$WORK/fetched/linuxptp_$DEBIAN_LINUXPTP.dsc"
fi
dpkg-source -x "$DSC" src
cd src

# The patches, in name order, as quilt patches of the Debian package.
mkdir -p debian/patches
for patch in "$HERE"/patches/*.patch; do
  cp "$patch" debian/patches/
  basename "$patch" >> debian/patches/series
done

# The variant says what it is to anything that needs it.
sed -i "s/^Architecture: linux-any\$/&\nProvides: linuxptp-statusbar (= $VARIANT)/" debian/control
grep -q "^Provides: linuxptp-statusbar (= $VARIANT)\$" debian/control

# A changelog entry gives the version. Its date is that of the linuxptp4avb
# changelog, so that the same tree builds the same package.
STAMP="$(dpkg-parsechangelog -l "$TREE/debian/changelog" -S Date)"
{
  echo "linuxptp ($VERSION) trixie; urgency=medium"
  echo
  echo "  * The statusbar variant, built by the linuxptp4avb package's scripts"
  echo "    from Debian's linuxptp $DEBIAN_LINUXPTP. Provides linuxptp-statusbar (= $VARIANT)."
  for patch in "$HERE"/patches/*.patch; do
    echo "  * debian/patches/$(basename "$patch"):"
    echo "    $(sed -n 's/^Description: //p' "$patch")"
  done
  echo
  echo " -- Jeff Koftinoff <jeff.koftinoff@statusbar.com>  $STAMP"
  echo
  cat debian/changelog
} > debian/changelog.new
mv debian/changelog.new debian/changelog

DEB_BUILD_OPTIONS="${DEB_BUILD_OPTIONS:-} noautodbgsym" dpkg-buildpackage -us -uc -b

mkdir -p "$OUT"
rm -f "$OUT"/linuxptp_*.deb "$OUT"/linuxptp_*.buildinfo "$OUT"/linuxptp_*.changes
mv "$WORK"/linuxptp_*.deb "$WORK"/linuxptp_*.buildinfo "$WORK"/linuxptp_*.changes "$OUT"/
ls -1 "$OUT"/linuxptp_*.deb
