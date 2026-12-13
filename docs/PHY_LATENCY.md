# PHY latency and the measured path delay

IEEE 802.1AS wants every event timestamp taken at the reference plane, the
boundary between the PHY and the cable. A MAC that stamps a frame stamps it
where the frame meets the MAC. The difference is the PHY's latency: a frame
leaves the connector some time after its transmit timestamp, and it arrived
at the connector some time before its receive timestamp. A port that does not
correct for this reports timestamps that are wrong by a constant, and the
constant depends on the PHY and on the link speed.

## What it does to the path delay

Pdelay measures `((t4 - t1) - (t3 - t2)) / 2`. The four latencies of the two
ports do not cancel. They add:

    measured = cable + (tx_A + rx_A + tx_B + rx_B) / 2

Each port can correct only its own two. A correction made by either port
lowers what both ports measure, by the same amount.

The measured delay matters twice:

- A port is asCapable only while the delay is at or under
  `neighborPropDelayThresh`. `gPTP-AVB.cfg` sets 900 ns; linuxptp's own
  `gPTP.cfg` sets 800 ns. Uncorrected latency can be most of that budget.
- The delay corrects every Sync a port receives. An error in it, and any
  difference between a port's transmit and receive latency, becomes a fixed
  error in the time the port takes from its grandmaster, which the path delay
  does not show.

## What was measured

2026-12-12. A Raspberry Pi 5 running this package's ptp4l, cabled directly to
an ST NUCLEO-H753ZI running Zephyr 4.5.0's gPTP stack. The board's PHY is a
LAN8742A, which is 100BASE-TX only, so the Pi's gigabit PHY negotiated
100BASE-TX. The cable was one metre long, which is about 5 ns.

| Correction applied | Delay measured by ptp4l | Delay measured by the board |
|---|---|---|
| none on either port | 967 to 988 ns | 988 to 1010 ns |
| 482 ns in and 482 ns out on the board only | 486 to 495 ns | 387 ns |
| the same on both ports | 12 to 17 ns | 33 ns |

With no correction the delay sat on the 900 ns limit, and ptp4l's asCapable
flag went up and down with the noise.

The corrections are estimates, not measurements of either PHY. The
uncorrected reading says the four latencies add up to about 1930 ns. That sum
was divided evenly: 964 ns for each port, 482 ns for each direction. How it
really divides between the two ports, and between transmit and receive on
each, is not known. The estimates make the path delay right. They do not
make the time offset right: that needs each direction measured, with a pulse
output on both ports or a scope on the cable.

The LAN8742A data sheet states no transmit or receive latency.

## The latency changes with the link speed

A PHY's latency at 100BASE-TX is not its latency at 1000BASE-T. The Pi above
stays asCapable against a gigabit peer with no correction. Against the
100 Mbit/s board the uncorrected reading was at the limit.

A port does not choose its speed once. The speed is negotiated at every link
up, and it changes when the cable is moved to another peer, when a peer or a
bridge is replaced, or when a link renegotiates.

## What linuxptp has, and the gap

ptp4l has two options for each port:

    ingressLatency   subtracted from every receive timestamp, in nanoseconds
    egressLatency    added to every transmit timestamp, in nanoseconds

They are read once, from the configuration file or the command line, and stay
as they were given for as long as ptp4l runs. There is one pair for a port,
whatever speed the link comes up at.

So a configuration can be right for one speed only. A Pi set up for a gigabit
bridge and then cabled to a 100 Mbit/s device measures a path delay several
hundred nanoseconds too long, and may refuse the link. Set up for 100 Mbit/s,
it is wrong at a gigabit by the same amount in the other direction.

This looks like a gap in linuxptp: the corrections belong to the pair of PHY
and negotiated speed, and ptp4l already watches the link state, so it could
take a pair for each speed and apply the one that matches whenever the link
comes up.

`gPTP-AVB.cfg` sets neither option today, so every port this package
configures reports uncorrected timestamps at every speed.

## What could be done here

Not done; listed for a decision.

1. Options in our linuxptp variant for a pair of latencies for each speed
   (10, 100, 1000 Mbit/s and up), chosen at link up, with today's two options
   as the fallback. Offered upstream, since the gap is not ours alone.
2. Without changing ptp4l: a hook at link up that reads the speed and
   restarts ptp4l with the pair for it. It costs a restart of the port at
   every link up, which the port goes through anyway.
3. Measured values for the PHYs we ship on, by speed, in place of the
   estimates above.

The run-time form used on the bench, for one speed and gone at the next
reboot:

    /run/systemd/system/gptp.service.d/bench-latency.conf
        [Service]
        ExecStart=
        ExecStart=/usr/sbin/ptp4l -f /etc/linuxptp/gPTP-AVB.cfg \
            --step_threshold ${STEP_THRESHOLD} -i ${PTP_INTERFACE} \
            --ingressLatency 482 --egressLatency 482

## One thing the bench showed about a grandmaster's clock

While ptp4l followed the board for a few seconds, it steered the Pi's
hardware clock by +6638 ppm to match a peer whose oscillator was that far
off. When the Pi became grandmaster again, ptp4l left the hardware clock at
that rate: a grandmaster does not steer its clock, and ptp4l does not put the
rate back. `phc_ctl eth0 freq 0` did. A port that has followed a bad clock
can be a bad grandmaster afterwards, until something resets its rate.
