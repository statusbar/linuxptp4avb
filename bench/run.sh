#!/usr/bin/env bash
# Run the gPTP bench: ptp4l with a configuration on one end of a veth pair,
# the test station (bench/pdelay_bench.py) on the other, in a container.
# Nothing touches the host's network or clocks.
#
# usage: bench/run.sh [--stock] [--deb FILE] [--cfg FILE] [--out DIR]
#                     [--after-cease valid|doubled] [group...]
#
#   group          lost, gm, multi (default: all three, each in its own
#                  container, side by side; "multi" takes about 13 minutes)
#   --deb FILE     the linuxptp variant package to test, for this host's
#                  architecture (default: the newest in DEB_OUTPUT)
#   --stock        test Debian's ptp4l instead, with the configuration less
#                  the options only the variant knows
#   --cfg FILE     the ptp4l configuration (default: src/gPTP-AVB.cfg)
#   --out DIR      where results and ptp4l logs go (default: bench/out)
#   --after-cease  see bench/pdelay_bench.py
#
# Exit status: 0 when every case passed, 1 otherwise.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TREE_DIR="$(dirname "$SCRIPT_DIR")"
ENGINE="${CONTAINER_ENGINE:-podman}"
DEBIAN_VERSION="${DEBIAN_VERSION:-trixie}"
DEB_OUTPUT="${DEB_OUTPUT:-$(dirname "$TREE_DIR")/deb-output}"
IMAGE="localhost/linuxptp4avb-bench:$DEBIAN_VERSION"

STOCK=0; DEB=""; CFG="$TREE_DIR/src/gPTP-AVB.cfg"; OUT="$SCRIPT_DIR/out"; AFTER=valid; GROUPS_WANTED=""
while [ $# -gt 0 ]; do
  case "$1" in
    --stock) STOCK=1 ;;
    --deb) DEB="$2"; shift ;;
    --cfg) CFG="$2"; shift ;;
    --out) OUT="$2"; shift ;;
    --after-cease) AFTER="$2"; shift ;;
    -h|--help) sed -n '2,21p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
    lost|gm|multi) GROUPS_WANTED="$GROUPS_WANTED $1" ;;
    *) echo "error: unknown argument '$1'" >&2; exit 2 ;;
  esac
  shift
done
[ -n "$GROUPS_WANTED" ] || GROUPS_WANTED="lost gm multi"

case "$(uname -m)" in
  arm64|aarch64) ARCH=arm64 ;;
  amd64|x86_64)  ARCH=amd64 ;;
  *)             ARCH="$(uname -m)" ;;
esac

mkdir -p "$OUT"
OUT="$(cd "$OUT" && pwd)"
if [ "$STOCK" = 1 ]; then
  KIND=stock
  # Debian's ptp4l refuses a configuration with an option it does not know,
  # and a clock_class_threshold above 248.
  grep -vE '^(pdelay_multiple_resp_(limit|tolerated)|clock_class_threshold)[[:space:]]' "$CFG" > "$OUT/stock.cfg"
  CFG="$OUT/stock.cfg"
else
  KIND=variant
  if [ -z "$DEB" ]; then
    DEB="$(ls -1t "$DEB_OUTPUT"/linuxptp_*statusbar*_"$ARCH".deb 2>/dev/null | head -1 || true)"
  fi
  if [ -z "$DEB" ] || [ ! -f "$DEB" ]; then
    echo "error: no linuxptp variant package for $ARCH. Build one with" >&2
    echo "         TARGET_PLATFORM=linux/$ARCH scripts/container-build.sh" >&2
    echo "       or name one with --deb, or test Debian's ptp4l with --stock." >&2
    exit 2
  fi
  cp "$DEB" "$OUT/linuxptp-under-test.deb"
fi
cp "$CFG" "$OUT/under-test.cfg"

# On SELinux hosts bind mounts must be relabelled; ",z" is a no-op elsewhere.
MOUNT_OPT=""
if [ "$(uname -s)" = "Linux" ]; then
  MOUNT_OPT=",z"
fi

if ! "$ENGINE" image exists "$IMAGE" >/dev/null 2>&1; then
  echo "=== building the bench image $IMAGE ==="
  "$ENGINE" build -t "$IMAGE" --build-arg "DEBIAN_VERSION=$DEBIAN_VERSION" \
    -f "$SCRIPT_DIR/Containerfile" "$SCRIPT_DIR"
fi

echo "=== gPTP bench: $KIND ptp4l, groups:$GROUPS_WANTED, results in $OUT ==="
PIDS=""
for group in $GROUPS_WANTED; do
  label="$KIND-$group"
  deb_env=""
  [ "$STOCK" = 1 ] || deb_env="-e PTP_DEB=/out/linuxptp-under-test.deb"
  # shellcheck disable=SC2086
  "$ENGINE" run --rm --cap-add NET_ADMIN --cap-add NET_RAW $deb_env \
    -v "$SCRIPT_DIR:/bench:ro$MOUNT_OPT" -v "$OUT:/out:rw$MOUNT_OPT" \
    "$IMAGE" /bench/in-container.sh "$label" /out/under-test.cfg "$AFTER" "$group" \
    > "$OUT/$label-results.txt" 2>&1 &
  PIDS="$PIDS $!"
done

FAILED=0
for pid in $PIDS; do
  wait "$pid" || FAILED=1
done
for group in $GROUPS_WANTED; do
  echo "--- $KIND-$group ($(sed -n '1p' "$OUT/$KIND-$group-results.txt"))"
  sed -n '/^== summary/,$p' "$OUT/$KIND-$group-results.txt" | sed '1d'
done
if [ "$FAILED" = 0 ]; then
  echo "=== every case passed ==="
else
  echo "=== not every case passed: see $OUT ==="
fi
exit "$FAILED"
