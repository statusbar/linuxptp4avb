#!/usr/bin/env python3
"""A gPTP test station for one ptp4l port, on the far end of a veth pair.

It answers the port's Pdelay_Req as a link partner would and, on demand, answers wrongly: no response, a
response without its follow-up, a wrong requesting clock, a late response, or two responses to one request
in several orders. It can also play a grandmaster one hop away. It records every PTP message the port
sends and judges the runs after Milan v1.3 4.2.6.2.5 and after these cases of the Avnu gPTP test plan:

  15.3      lost and late responses
  15.4 A    a response with the wrong requesting clock
  15.7 A    the same response twice
  18.1      cease Pdelay_Req after multiple responses

The port under test runs with software timestamps, so this proves ptp4l's logic and nothing about timing.

usage: pdelay_bench.py [--after-cease valid|doubled] <station interface> <port's interface> <label> [group...]
  groups: lost, gm, multi (default: all three)
  --after-cease valid    once the port has ceased, the first Pdelay_Req after a long silence gets valid
                         responses, as the plan's 18.1 does (default)
  --after-cease doubled  the doubled responses carry on, to show what the port does in the meantime
"""

import argparse
import select
import socket
import struct
import subprocess
import sys
import time

DST = bytes.fromhex("0180c200000e")
MAC_A = bytes.fromhex("020000aa0001")  # the link partner
MAC_B = bytes.fromhex("020000bb0002")  # a second device answering on the link
ID_A = MAC_A[:3] + b"\xff\xfe" + MAC_A[3:] + b"\x00\x01"
ID_B = MAC_B[:3] + b"\xff\xfe" + MAC_B[3:] + b"\x00\x01"
NAMES = {0x0: "Sync", 0x2: "Pdelay_Req", 0x3: "Pdelay_Resp", 0x8: "Follow_Up", 0xA: "Pdelay_Resp_Follow_Up",
         0xB: "Announce", 0xC: "Signaling", 0xD: "Management"}
SYNC, PREQ, ANNOUNCE = 0x0, 0x2, 0xB
CEASE_GAP = 2.5  # seconds without an Announce that count as "ceased" (the plan: 2 announce intervals or more)
SO_TIMESTAMPNS = 35
PACKET_OUTGOING = 4


def now_ns():
    return time.clock_gettime_ns(time.CLOCK_REALTIME)


def stamp(ns):
    sec, nsec = divmod(ns, 1_000_000_000)
    return struct.pack("!HII", sec >> 32, sec & 0xFFFFFFFF, nsec)


def header(mtype, source, seq, two_step, length=54, control=5, logint=0x7F):
    """An IEEE 802.1AS-2011 header: transportSpecific 1, versionPTP 2."""
    flags = bytes([0x02 if two_step else 0x00, 0x08])
    return struct.pack("!BBHBB2sq4s10sHBb", 0x10 | mtype, 0x02, length, 0, 0, flags, 0, bytes(4), source, seq, control, logint)


def frame(mac, payload):
    return (DST + mac + b"\x88\xf7" + payload).ljust(60, b"\0")


class Station:
    def __init__(self, ifname, dut_ifname):
        self.dut_ifname = dut_ifname
        self.s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0003))
        self.s.bind((ifname, 0))
        self.s.setsockopt(socket.SOL_SOCKET, SO_TIMESTAMPNS, 1)  # the kernel's receive time
        mreq = struct.pack("iHH8s", socket.if_nametoindex(ifname), 1, 0, bytes(8))  # PACKET_MR_PROMISC
        self.s.setsockopt(263, 1, mreq)
        self.log = []  # (seconds, message type, sequence, version octet)
        self.pending = []  # (due seconds, callable)
        self.policy = lambda k, gap: "valid"
        self.k = 0
        self.last_req = 0.0
        self.sent = {}
        self.gm = None  # (priority1, clock class) of the grandmaster this station plays, or None
        self.gm_seq = 0
        self.gm_next = 0.0

    # ---- sending

    def later(self, seconds, payload_frame):
        self.pending.append((time.time() + seconds, lambda: self.s.send(payload_frame)))

    def respond(self, action, payload, t2):
        self.sent[action] = self.sent.get(action, 0) + 1
        requester = payload[20:30]
        seq = struct.unpack("!H", payload[30:32])[0]

        def resp(mac, ident, to=requester):
            return frame(mac, header(0x3, ident, seq, True) + stamp(t2) + to)

        def follow_up(mac, ident, t3):
            return frame(mac, header(0xA, ident, seq, False) + stamp(t3) + requester)

        if action == "none":
            return
        if action == "late":
            self.pending.append((time.time() + 0.4, lambda: self.send_pair(MAC_A, ID_A, seq, t2, requester)))
            return
        if action == "badclock":
            t3 = now_ns()
            self.s.send(resp(MAC_A, ID_A, bytes([requester[0] ^ 0x55]) + requester[1:]))
            self.s.send(follow_up(MAC_A, ID_A, t3))
            return
        if action == "nofup":
            self.s.send(resp(MAC_A, ID_A))
            return
        if action in ("doubleA", "doubleB"):
            # Two devices answer; the one follow-up comes 3 ms later, as the plan orders them. Sent with no
            # gap, ptp4l may read the follow-up (its general socket) before the second response (its event
            # socket), which is the "afterA" case below.
            t3 = now_ns()
            self.s.send(resp(MAC_A, ID_A))
            self.s.send(resp(MAC_B, ID_B))
            mac, ident = (MAC_A, ID_A) if action == "doubleA" else (MAC_B, ID_B)
            self.later(0.003, follow_up(mac, ident, t3))
            return
        if action in ("strangerFirst", "dup"):
            # strangerFirst: the other device's response comes before the known peer's.
            # dup: the known peer's response arrives twice (the plan's 15.7 part A).
            t3 = now_ns()
            first = (MAC_B, ID_B) if action == "strangerFirst" else (MAC_A, ID_A)
            self.s.send(resp(*first))
            self.s.send(resp(MAC_A, ID_A))
            self.later(0.003, follow_up(MAC_A, ID_A, t3))
            return
        if action == "validB":
            self.send_pair(MAC_B, ID_B, seq, t2, requester)
            return
        if action == "afterA":
            # The second device answers after the first one's follow-up.
            self.send_pair(MAC_A, ID_A, seq, t2, requester)
            self.later(0.003, resp(MAC_B, ID_B))
            return
        self.send_pair(MAC_A, ID_A, seq, t2, requester)

    def send_pair(self, mac, ident, seq, t2, requester):
        t3 = now_ns()
        self.s.send(frame(mac, header(0x3, ident, seq, True) + stamp(t2) + requester))
        self.s.send(frame(mac, header(0xA, ident, seq, False) + stamp(t3) + requester))

    def play_grandmaster(self, now):
        """Sync and Follow_Up eight times a second, an Announce with every eighth: a grandmaster one hop away."""
        if self.gm is None or now < self.gm_next:
            return
        self.gm_next = max(self.gm_next + 0.125, now)
        priority1, clock_class = self.gm
        seq = self.gm_seq
        self.gm_seq += 1
        self.s.send(frame(MAC_A, header(SYNC, ID_A, seq, True, 44, 0, -3) + bytes(10)))
        info = struct.pack("!HH3s3siH12si", 0x0003, 28, b"\x00\x80\xc2", b"\x00\x00\x01", 0, 0, bytes(12), 0)
        self.s.send(frame(MAC_A, header(0x8, ID_A, seq, False, 76, 2, -3) + stamp(now_ns()) + info))
        if seq % 8 == 0:
            body = (bytes(10) + struct.pack("!hBB", 37, 0, priority1) + struct.pack("!BBH", clock_class, 0xFE, 0x4100)
                    + struct.pack("!B", 248) + ID_A[:8] + struct.pack("!HB", 0, 0xA0))
            trace = struct.pack("!HH", 0x0008, 8) + ID_A[:8]
            self.s.send(frame(MAC_A, header(ANNOUNCE, ID_A, seq // 8, False, 76, 5, 0) + body + trace))

    # ---- receiving

    def on_frame(self, data, t_ns, pkttype):
        if pkttype == PACKET_OUTGOING or len(data) < 48 or data[12:14] != b"\x88\xf7":
            return
        p = data[14:]
        if p[20:30] in (ID_A, ID_B):
            return
        mtype, t = p[0] & 0xF, t_ns / 1e9
        self.log.append((t, mtype, struct.unpack("!H", p[30:32])[0], p[1]))
        if mtype == PREQ:
            gap = t - self.last_req if self.last_req else 0.0
            self.last_req = t
            action = self.policy(self.k, gap)
            self.k += 1
            self.respond(action, p, t_ns)

    def run(self, seconds, until=None):
        end = time.time() + seconds
        while True:
            now = time.time()
            if now >= end:
                return False
            self.play_grandmaster(now)
            for item in [x for x in self.pending if x[0] <= now]:
                self.pending.remove(item)
                item[1]()
            ready, _, _ = select.select([self.s], [], [], max(0.0, min(0.001 if self.pending else 0.02, end - now)))
            if ready:
                data, anc, _, addr = self.s.recvmsg(2048, 128)
                t_ns = now_ns()
                for level, kind, value in anc:
                    if level == socket.SOL_SOCKET and kind == SO_TIMESTAMPNS and len(value) >= 16:
                        sec, nsec = struct.unpack("qq", value[:16])
                        t_ns = sec * 1_000_000_000 + nsec
                self.on_frame(data, t_ns, addr[2])
            if until and until():
                return True

    # ---- reading the log

    def set_policy(self, policy):
        self.policy, self.k, self.sent = policy, 0, {}

    def times(self, mtype, t0=0.0, t1=1e18):
        return [e[0] for e in self.log if e[1] == mtype and t0 <= e[0] <= t1]

    def max_gap(self, mtype, t0, t1):
        ts = [t0] + self.times(mtype, t0, t1) + [t1]
        return max(b - a for a, b in zip(ts, ts[1:]))

    def establish(self, timeout=60):
        """Valid responses until Announces arrive steadily."""
        self.set_policy(lambda k, gap: "valid")
        return self.run(timeout, lambda: len(self.times(ANNOUNCE, time.time() - 3.6)) >= 3)


def bursts(times, t0):
    """Times as bursts: 'start..end (count)' relative to t0, a new burst after 2.5 s of nothing."""
    out, group = [], []
    for t in times:
        if group and t - group[-1] > CEASE_GAP:
            out.append(group)
            group = []
        group.append(t)
    if group:
        out.append(group)
    return ", ".join(f"{g[0] - t0:+.1f}..{g[-1] - t0:+.1f} s ({len(g)})" for g in out) or "none"


def lost_series(st, name, bad, max_n, must_survive):
    """The plan's 15.3 / 15.4 loop: one valid exchange, then N bad ones, N rising."""
    print(f"\n== {name}: after each valid exchange, the next N get '{bad}'")
    first_cease = None
    for n in range(1, max_n + 1):
        if not st.establish():
            print(f"   N={n}: asCapable never came back in 60 s")
            continue
        st.set_policy(lambda k, gap, n=n: "valid" if k % (n + 1) == 0 else bad)
        w0 = time.time()
        st.run(max(10, 2 * (n + 1) + 4))
        w1 = time.time()
        gap_a, gap_p = st.max_gap(ANNOUNCE, w0, w1), st.max_gap(PREQ, w0, w1)
        ceased = gap_a >= CEASE_GAP
        if ceased and first_cease is None:
            first_cease = n
        print(f"   N={n}: longest Announce gap {gap_a:5.1f} s, longest Pdelay_Req gap {gap_p:4.1f} s"
              f" -> Announce {'CEASED' if ceased else 'kept going'}")
    if must_survive:
        verdict = "PASS" if first_cease is None else "FAIL"
        print(f"   {verdict}: late responses up to N={max_n} " + ("never" if first_cease is None else f"at N={first_cease}")
              + " stopped Announce (the plan and Milan 4.2.6.2.6: they must not)")
    else:
        verdict = "PASS" if first_cease in (3, 4) else "FAIL"
        print(f"   {verdict} against IEEE 802.1AS-2011 (cease at N = 3 or 4): first cease at N={first_cease}")
    return verdict


def multi_few(st, m, action):
    print(f"\n== 18.1 part {'B' if m == 1 else 'C'}: {m} exchange(s) with two responses ({action}), then valid")
    if not st.establish():
        print("   asCapable never came back in 60 s")
        return "FAIL"
    st.set_policy(lambda k, gap: action if k < m else "valid")
    w0 = time.time()
    st.run(10)
    w1 = time.time()
    gap_a, gap_p = st.max_gap(ANNOUNCE, w0, w1), st.max_gap(PREQ, w0, w1)
    verdict = "PASS" if gap_a < CEASE_GAP and gap_p < CEASE_GAP else "FAIL"
    print(f"   longest Announce gap {gap_a:.1f} s, longest Pdelay_Req gap {gap_p:.1f} s")
    print(f"   {verdict}: the port must stop neither Announce nor Pdelay_Req")
    return verdict


def multi_cease(st, action, after_cease, observe, toggle):
    title = "18.1 part A" + (", then a link toggle" if toggle else "")
    print(f"\n== {title}: two responses to every Pdelay_Req ({action})")
    if not st.establish():
        print("   asCapable never came back in 60 s")
        return "FAIL"
    state = {"valid": False}

    def policy(k, gap):
        if after_cease == "valid" and gap > 8.0:
            state["valid"] = True  # the plan's A:7: valid responses once the port asks again
        return "valid" if state["valid"] else action

    st.set_policy(policy)
    t0 = time.time()
    stopped = st.run(40, lambda: st.last_req > t0 and time.time() - st.last_req > 3.5)
    doubled = st.sent.get(action, 0)
    if not stopped:
        print(f"   FAIL: Pdelay_Req never stopped in 40 s ({doubled} doubled exchanges)")
        return "FAIL"
    first = st.times(PREQ, t0)[0]
    last_req = st.last_req
    ann = st.times(ANNOUNCE, first)
    print(f"   Pdelay_Req stopped after {doubled} doubled exchanges, {last_req - first:.1f} s after the first one")
    print(f"   last Announce {ann[-1] - first:+.1f} s from the first doubled exchange" if ann else "   no Announce after the first")
    if toggle:
        st.run(10)
        subprocess.run(["ip", "link", "set", st.dut_ifname, "down"], check=True)
        st.run(2)
        subprocess.run(["ip", "link", "set", st.dut_ifname, "up"], check=True)
        t_up = time.time()
        print(f"   link toggled {t_up - last_req:.0f} s into the silence")
    if after_cease == "valid":
        st.run(observe, lambda: st.last_req > last_req)
    else:
        st.run(observe)
    later = st.times(PREQ, last_req + 0.001)
    if not later:
        print(f"   Pdelay_Req did not come back in {time.time() - last_req:.0f} s")
        return "FAIL"
    silence = later[0] - last_req
    print(f"   Pdelay_Req came back after {silence:.1f} s of silence")
    if after_cease == "doubled":
        print(f"   with the doubled responses carrying on, Pdelay_Req bursts: {bursts(st.times(PREQ, first), first)}")
        print(f"   Announce bursts: {bursts(st.times(ANNOUNCE, first), first)}")
    else:
        t_back = later[0]
        got = st.run(40, lambda: len(st.times(ANNOUNCE, t_back)) >= 2)
        a = st.times(ANNOUNCE, t_back)
        print(f"   valid responses from then on: Announce {'back after %.1f s' % (a[0] - t_back) if got else 'NOT back in 40 s'}")
    third = "yes" if doubled == 3 else f"no, {doubled}"
    if toggle:
        verdict = "PASS" if later[0] - t_up < 30 and doubled == 3 else "FAIL"
        print(f"   {verdict}: cease on the third doubled exchange ({third}),"
              f" and a link toggle resumes Pdelay_Req ({later[0] - t_up:.1f} s after link up)")
        return verdict
    five = 270 <= silence <= 330
    verdict = "PASS" if doubled == 3 and five else "FAIL"
    print(f"   {verdict}: cease on the third doubled exchange ({third}), silent 5 min +/- 0.5 ({'yes' if five else 'no'})")
    return verdict


def neighbour_change(st):
    print("\n== the neighbour changes: another port answers from now on, alone")
    if not st.establish():
        print("   asCapable never came back in 60 s")
        return "FAIL"
    st.set_policy(lambda k, gap: "validB")
    w0 = time.time()
    st.run(15)
    w1 = time.time()
    gap = st.max_gap(ANNOUNCE, w0, w1)
    back = len(st.times(ANNOUNCE, w1 - 3.6, w1)) >= 3
    verdict = "PASS" if back else "FAIL"
    print(f"   longest Announce gap {gap:.1f} s; Announce {'flowing again' if back else 'NOT back'} 15 s after the change")
    print(f"   {verdict}: the port takes the new neighbour")
    return verdict


def better_grandmaster(st, clock_class):
    print(f"\n== a better grandmaster appears: priority1 200, clock class {clock_class}")
    if not st.establish():
        print("   asCapable never came back in 60 s")
        return "FAIL"
    st.gm, st.gm_next = (200, clock_class), time.time()
    w0 = time.time()
    st.run(14)
    w1 = time.time()
    st.gm = None
    late_a, late_s = len(st.times(ANNOUNCE, w1 - 6, w1)), len(st.times(SYNC, w1 - 6, w1))
    yields = late_a == 0 and late_s == 0
    first = st.times(ANNOUNCE, w0, w1)
    print(f"   in the last 6 s the port sent {late_a} Announce and {late_s} Sync"
          + (f"; its last Announce came {first[-1] - w0:.1f} s after the grandmaster's first" if yields and first else ""))
    verdict = "PASS" if yields else "FAIL"
    print(f"   {verdict}: the port {'takes it as its grandmaster' if yields else 'goes on as grandmaster itself'}"
          " (802.1AS BMCA: priority1 decides)")
    return verdict


def main():
    ap = argparse.ArgumentParser(description="A gPTP test station for one ptp4l port on a veth pair.")
    ap.add_argument("--after-cease", choices=["valid", "doubled"], default="valid")
    ap.add_argument("station_interface")
    ap.add_argument("port_interface")
    ap.add_argument("label")
    ap.add_argument("groups", nargs="*", default=["lost", "gm", "multi"])
    args = ap.parse_args()
    st = Station(args.station_interface, args.port_interface)
    print(f"gPTP bench, {args.label}, groups {' '.join(args.groups)}, {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}")
    print(f"start: Announce {'flowing' if st.establish(90) else 'NEVER SEEN'}")
    results = {}
    if "lost" in args.groups:
        results["15.3 A lost Pdelay_Resp"] = lost_series(st, "15.3 part A", "none", 5, False)
        results["15.3 B lost Follow_Up"] = lost_series(st, "15.3 part B", "nofup", 5, False)
        results["15.4 A wrong requesting clock"] = lost_series(st, "15.4 part A", "badclock", 5, False)
        results["15.3 D late responses"] = lost_series(st, "15.3 part D", "late", 4, True)
    if "gm" in args.groups:
        results["a better grandmaster, clock class 248"] = better_grandmaster(st, 248)
        results["a better grandmaster, clock class 255"] = better_grandmaster(st, 255)
    if "multi" in args.groups:
        results["18.1 B one doubled"] = multi_few(st, 1, "doubleA")
        results["18.1 C two doubled"] = multi_few(st, 2, "doubleA")
        results["18.1 B one doubled, follow-up from the second"] = multi_few(st, 1, "doubleB")
        results["18.1 C two doubled, follow-up from the second"] = multi_few(st, 2, "doubleB")
        results["one second response after the follow-up"] = multi_few(st, 1, "afterA")
        results["18.1 B one doubled, the other device first"] = multi_few(st, 1, "strangerFirst")
        results["18.1 C two doubled, the other device first"] = multi_few(st, 2, "strangerFirst")
        results["the neighbour changes"] = neighbour_change(st)
        results["15.7 A the same response twice, then a link toggle"] = multi_cease(st, "dup", args.after_cease, 40, True)
        results["18.1 A the other device first, then a link toggle"] = multi_cease(st, "strangerFirst", args.after_cease, 40, True)
        long_wait = 345 if args.after_cease == "valid" else 70
        results["18.1 A cease, 5 minutes"] = multi_cease(st, "doubleA", args.after_cease, long_wait, False)
        results["18.1 A cease, link toggle"] = multi_cease(st, "doubleB", args.after_cease, 40, True)
        if args.after_cease == "valid":
            results["18.1 A cease, 5 minutes, follow-up from the second"] = multi_cease(st, "doubleB", "valid", 345, False)
    st.establish()
    print("\n== what the port sent, whole run")
    for mtype in sorted({e[1] for e in st.log}):
        vers = sorted({e[3] for e in st.log if e[1] == mtype})
        count = sum(1 for e in st.log if e[1] == mtype)
        print(f"   {NAMES.get(mtype, hex(mtype)):<22} {count:6d}   version octet " + ", ".join(f"0x{v:02x}" for v in vers))
    vers = sorted({e[3] for e in st.log})
    is_2011 = vers == [0x02]
    print("   header: " + ("minorVersionPTP 0, as an IEEE 802.1AS-2011 device" if is_2011 else
                           "minorVersionPTP 1, as an IEEE 802.1AS-2020 device" if vers == [0x12] else str(vers)))
    print("   Signaling messages: " + str(sum(1 for e in st.log if e[1] == 0xC)))
    results["the header of an IEEE 802.1AS-2011 device"] = "PASS" if is_2011 else "FAIL"
    print("\n== summary")
    for name, verdict in results.items():
        print(f"   {verdict}  {name}")
    return 0 if all(v == "PASS" for v in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
