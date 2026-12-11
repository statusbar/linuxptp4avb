#!/usr/bin/env bash
# Build the linuxptp4avb .deb and the statusbar variant of Debian's
# linuxptp .deb inside a container.
#
# linuxptp4avb is a pure debhelper build (Architecture: all). The linuxptp
# variant (linuxptp/build.sh) is compiled for TARGET_PLATFORM. The
# cross-arch + bind-mount probes are kept identical to the statusbar-*
# per-package scripts so this slots into the same workflow. Writes to the
# shared output directory (DEB_OUTPUT, default <export-root>/deb-output).
set -euo pipefail

PKG="linuxptp4avb"
DEBIAN_VERSION="${DEBIAN_VERSION:-trixie}"
TARGET_PLATFORM="${TARGET_PLATFORM:-linux/arm64}"
ENGINE="${CONTAINER_ENGINE:-podman}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TREE_DIR="$(dirname "$SCRIPT_DIR")"
EXPORT_ROOT="$(dirname "$TREE_DIR")"
DEB_OUTPUT="${DEB_OUTPUT:-$EXPORT_ROOT/deb-output}"
TARGET_ARCH="${TARGET_PLATFORM##*/}"
# The source package the image fetches is part of its name, so that a host
# with an older image builds the new one.
. "$TREE_DIR/linuxptp/variant.conf"
# Named with its registry, localhost: podman takes a name without one for a
# short name, and with --platform on a terminal it then asks which registry
# to pull it from, though the image is here.
IMAGE="localhost/linuxptp4avb-deb-builder:$DEBIAN_VERSION-$TARGET_ARCH-linuxptp-$DEBIAN_LINUXPTP"

# Cross-arch builds (e.g. linux/arm64 on an x86_64 host) need qemu-user-static
# registered with the kernel's binfmt_misc. Detect and explain instead of
# letting the container die with a cryptic "exec format error".
case "$TARGET_ARCH" in
  arm64) KERNEL_ARCH="aarch64" ;;
  amd64) KERNEL_ARCH="x86_64" ;;
  *)     KERNEL_ARCH="$TARGET_ARCH" ;;
esac
case "$(uname -m)" in
  arm64|aarch64) HOST_ARCH="aarch64" ;;
  amd64|x86_64)  HOST_ARCH="x86_64" ;;
  *)             HOST_ARCH="$(uname -m)" ;;
esac
if [ "$HOST_ARCH" != "$KERNEL_ARCH" ] \
   && ! ls /proc/sys/fs/binfmt_misc/qemu-"$KERNEL_ARCH"* >/dev/null 2>&1; then
  echo "error: host $(uname -m) cannot run $TARGET_PLATFORM containers." >&2
  echo "       qemu-user-static binfmt_misc handler is not registered. Install:" >&2
  echo "         Debian/Ubuntu: sudo apt install qemu-user-static binfmt-support" >&2
  echo "         Fedora/RHEL:   sudo dnf install qemu-user-static" >&2
  echo "         Generic:       $ENGINE run --rm --privileged \\" >&2
  echo "                          docker.io/multiarch/qemu-user-static --reset -p yes" >&2
  exit 1
fi

# On SELinux hosts bind mounts must be relabelled; ",z" is a no-op elsewhere.
MOUNT_OPT=""
if [ "$(uname -s)" = "Linux" ]; then
  MOUNT_OPT=",z"
fi

mkdir -p "$DEB_OUTPUT"

if ! "$ENGINE" image exists "$IMAGE" >/dev/null 2>&1; then
  echo "=== building builder image $IMAGE ==="
  "$ENGINE" build -t "$IMAGE" \
    --platform "$TARGET_PLATFORM" \
    --build-arg "DEBIAN_VERSION=$DEBIAN_VERSION" \
    --build-arg "DEBIAN_LINUXPTP=$DEBIAN_LINUXPTP" \
    -f "$TREE_DIR/Containerfile" "$TREE_DIR"
fi

# On macOS the engine runs in a VM that mounts only some host directories;
# probe up front rather than failing later with a cryptic statfs error.
check_mountable() {
  if ! "$ENGINE" run --rm --platform "$TARGET_PLATFORM" \
       -v "$1:/_mountcheck:ro$MOUNT_OPT" "$IMAGE" true >/dev/null 2>&1; then
    echo "error: $ENGINE cannot bind-mount '$1' — it is not under a host" >&2
    echo "       directory the $ENGINE VM mounts. Move the export under a" >&2
    echo "       mounted path (commonly /Volumes/... on macOS), or add it:" >&2
    echo "         $ENGINE machine stop && $ENGINE machine rm &&" >&2
    echo "         $ENGINE machine init -v \"$1:$1\" && $ENGINE machine start" >&2
    exit 1
  fi
}
check_mountable "$TREE_DIR"
check_mountable "$DEB_OUTPUT"

echo "=== building $PKG .deb (Debian $DEBIAN_VERSION) ==="
"$ENGINE" run --rm \
  --platform "$TARGET_PLATFORM" \
  -v "$TREE_DIR:/src:ro$MOUNT_OPT" \
  -v "$DEB_OUTPUT:/debs:rw$MOUNT_OPT" \
  "$IMAGE" bash -euo pipefail -c '
    # /src is read-only; dpkg-buildpackage writes its artifacts one level
    # above the source tree, so copy to a writable workspace first.
    mkdir -p /work/linuxptp4avb
    cp -a /src/. /work/linuxptp4avb/
    cd /work/linuxptp4avb
    dpkg-buildpackage -us -uc -b
    rm -f /debs/linuxptp4avb_*.deb \
          /debs/linuxptp4avb_*.buildinfo \
          /debs/linuxptp4avb_*.changes
    mv /work/linuxptp4avb_*.deb \
       /work/linuxptp4avb_*.buildinfo \
       /work/linuxptp4avb_*.changes \
       /debs/
    # The statusbar variant of linuxptp, from the source package in the image.
    /work/linuxptp4avb/linuxptp/build.sh /debs
  '

echo "=== $PKG packages in $DEB_OUTPUT ==="
ls -1 "$DEB_OUTPUT"/linuxptp4avb_*.deb "$DEB_OUTPUT"/linuxptp_*.deb 2>/dev/null || true
