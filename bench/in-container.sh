#!/bin/bash
# Inside the bench container: a veth pair, ptp4l on one end with the
# configuration under test and software timestamps, the test station on the
# other. ptp4l never adjusts a clock here (free_running), and the neighbor
# delay threshold is lifted: software timestamps measure tens of microseconds
# on a veth pair.
#
# usage: in-container.sh <label> <ptp4l configuration> <after-cease> <group>
# PTP_DEB, when set, is a linuxptp package to install over Debian's first.
set -u
LABEL="$1"; CFG="$2"; AFTER="$3"; GROUP="$4"
if [ -n "${PTP_DEB:-}" ]; then
  dpkg -i "$PTP_DEB" > /dev/null || exit 3
fi
echo "ptp4l: linuxptp $(dpkg-query -W -f '${Version}' linuxptp)"
ip link add vdut type veth peer name vts || exit 3
ip link set vdut up
ip link set vts up
# ptp4l logs to the container's own file system and the log is copied out at
# the end: a write to a bind mount can stall for hundreds of milliseconds, and
# a ptp4l that waits on its log sends its next Announce late.
ptp4l -f "$CFG" -i vdut -S -m -l 7 --free_running 1 --neighborPropDelayThresh 100000000 \
  --uds_address /tmp/ptp4l --uds_ro_address /tmp/ptp4lro > /tmp/ptp4l.log 2>&1 &
PTP=$!
python3 -u /bench/pdelay_bench.py --after-cease "$AFTER" vts vdut "$LABEL" "$GROUP"
RC=$?
if ! kill "$PTP" 2>/dev/null; then
  echo "ptp4l had stopped by itself; the end of its log:"
  tail -5 /tmp/ptp4l.log
  RC=3
fi
cp /tmp/ptp4l.log "/out/$LABEL-ptp4l.log"
exit "$RC"
