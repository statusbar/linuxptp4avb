# linuxptp4avb

A Debian package that runs ptp4l as an IEEE 802.1AS (gPTP) port for AVB.
It ships `gptp.service`, the profile `/etc/linuxptp/gPTP-AVB.cfg`,
`/etc/default/gptp` for the interface and step threshold, and
`gptp@.service` for a ptp4l on each further interface.

- The profile can act as grandmaster at a low priority (priority1 248), so
  a node follows any better grandmaster and serves time when there is none.
- A link where more than one gPTP port answers Pdelay (a second ptp4l on
  the interface, say) silences this node's Pdelay requests for 5 minutes,
  as Milan v1.3 4.2.6.2.5 asks, or until the link toggles.
- The port presents itself as an IEEE 802.1AS-2011 device, the edition
  Milan v1.3 names.
- ptp4l steers only the network card's clock (the PHC). The system clock is
  left to the NTP daemon this package depends on (chrony), and no phc2sys
  runs.

Build with `./build.sh` on Debian, or with `scripts/container-build.sh`
under podman. Install with
`sudo apt install ./deb-output/linuxptp4avb_<ver>_all.deb`.

Read next: [Configure](#configure), [Migration](#migration).

> Portions of this repository were developed with assistance from Claude,
> an AI model by Anthropic. The underlying ptp4l binary is upstream linuxptp
> under its own license; this repository contains my own Debian packaging and
> IEEE 802.1AS gPTP profile around it, with Claude assisting in refactoring and
> in validating the profile against 802.1AS. All architectural decisions, final
> implementations, and engineering judgments are my own, and any errors are mine
> alone.

## Two clocks, kept apart

`ptp4l` disciplines **only the NIC PHC** (`/dev/ptp0`) to the gPTP
grandmaster that the best master clock algorithm (BMCA) picks: usually the
AVB switch, or another device with a better priority1, or this node when it
hears nothing better. The PHC is the AVTP media timebase. ptp4l does **not**
touch `CLOCK_REALTIME`, and this package ships **no `phc2sys`**.
`CLOCK_REALTIME` is owned by **chrony** (a package dependency), which you
point at the site's GPS-locked NTP server. The PHC (gPTP epoch) and
`CLOCK_REALTIME` (GPS/UTC epoch) are kept independent on purpose: a local
gPTP grandmaster's epoch is often not UTC.

The design, the clock map and how the AVB entity reconciles the two clocks
are in the avb repository's `docs/GPS_MEDIA_CLOCK.md`
([`../avb/docs/GPS_MEDIA_CLOCK.md`](../avb/docs/GPS_MEDIA_CLOCK.md) in an
umbrella checkout). avb's `docs/LINUXPTP.md` covers ptp4l settings and how
statusbar reads grandmaster state from ptp4l.

### Grandmaster capable

The profile sets `gmCapable 1`, `priority1 248` and `priority2 254`. Milan
v1.3 (4.3.1.1) has every Talker grandmaster capable, and 248 is the default
priority1 it gives such a device (4.2.6.2.1). A switch or device with a
better (lower) priority1 wins the BMCA. At startup, before the first
Announce arrives, the node may take the role for a few seconds and hand it
over at that Announce.

Sending Sync as grandmaster needs a TX timestamp on a 58-octet frame. The
Raspberry Pi 5's macb driver drops the TX timestamp of any frame shorter
than 60 octets unless it is patched; the statusbar rtkernel variant
`6.12.90-nohzfull-rt+` carries the patch. On an unpatched kernel ptp4l
faults as grandmaster ("send sync failed").

`neighborPropDelayThresh` is 900 ns (Milan sets 800 ns on copper). The Pi 5
links measure 242 to 326 ns.

### An 802.1AS-2011 port

Milan v1.3 (4.2.6) names IEEE 802.1AS-2011 with Cor1-2013 and Cor2-2015.
ptp4l 4 marks its messages minorVersionPTP 1 by default, as an
802.1AS-2020 device does, yet it has no Signaling message with the
gPTP-capable TLV and keeps the 2011 defaults. The profile sets
`ptp_minor_version 0`, so the header is a 2011 device's. A 2020 neighbour
still takes the port as asCapable on domain 0 (802.1AS-2020 11.2.2).

### Lost and multiple Pdelay responses

ptp4l acts when a count exceeds `allowedLostResponses`, and it uses that
one option for two counts. The profile sets 2:

- asCapable drops at the third Pdelay_Req in a row without a valid
  response. Late responses, inside the request interval, are not lost.
- At the third Pdelay_Req in a row answered by more than one port, ptp4l
  faults the port and sends nothing for `fault_badpeernet_interval`, 300 s
  here, or until the link toggles (Milan v1.3 4.2.6.2.5).

Two things ptp4l 4.2 does that no option changes: one such doubled
exchange costs asCapable for about 3 s, and a second response that arrives
after the first one's follow-up faults the port at once for 16 s
(`fault_reset_interval`).

Both options need linuxptp 4.2, which the package depends on.

### Why gptp.service starts after network.target

ptp4l needs its link, not an IP address, so the unit orders after
`network.target`. It used to order after `network-online.target`, and on a
link with no DHCP server (a cable straight to a computer) that target waits
out NetworkManager-wait-online: in one boot test ptp4l started 119 s after
NetworkManager. If the interface is not there yet when ptp4l starts,
`Restart=on-failure` (every 2 s) retries until it is.

## What it ships

| Path | Type | Notes |
|---|---|---|
| `/usr/lib/systemd/system/gptp.service` | systemd unit | Runs `ptp4l -f /etc/linuxptp/gPTP-AVB.cfg --step_threshold $STEP_THRESHOLD -i $PTP_INTERFACE`, after `network.target`. Type=simple, restarts on failure. Enabled+started on install. |
| `/etc/linuxptp/gPTP-AVB.cfg` | conffile | 802.1AS ptp4l profile. **Disciplines only the PHC, never `CLOCK_REALTIME`.** Named to avoid confusion with linuxptp's own example `gPTP.cfg` under `/usr/share/doc`. |
| `/usr/lib/systemd/system/gptp@.service` | systemd template | One more ptp4l per instance interface, `gptp@eth1` for `eth1`, with its own management sockets (`/var/run/ptp4l-eth1`, `/var/run/ptp4l-eth1-ro`). Installed, never enabled or started on install. See [A second interface](#a-second-interface). |
| `/etc/default/gptp` | conffile | `PTP_INTERFACE`, `STEP_THRESHOLD` |

There is **no** `phc2sys-gptp.service` — it was removed in 0.3.0. The package's
`postinst` actively stops/disables any leftover `phc2sys-gptp.service` from
versions ≤ 0.2.0 so it can't fight chrony for `CLOCK_REALTIME`.

`Depends:` `linuxptp` (the `ptp4l` binary) and `chrony` (disciplines
`CLOCK_REALTIME` from GPS).

## Install

On a Debian Trixie (or compatible) host:

    sudo apt install ./deb-output/linuxptp4avb_<ver>_all.deb

This automatically:

- pulls in `linuxptp` and `chrony` as dependencies,
- enables and starts `gptp.service`.

The result: `ptp4l` locks the PHC to the gPTP grandmaster on the network, or
serves as grandmaster when there is no better one; chrony, configured
separately, locks `CLOCK_REALTIME` to GPS. The two clocks stay decoupled; the
AVB audio entity reconciles them (gPTP timestamps, GPS-derived media
frequency). avb's `docs/GPS_MEDIA_CLOCK.md` covers the chrony and entity side.

## Migration

- **From a hand-installed `/etc/systemd/system/ptp4l.service`:** remove it first
  so two units don't race to drive `ptp4l` on the same interface:

      sudo systemctl disable --now ptp4l
      sudo rm /etc/systemd/system/ptp4l.service

- **From ≤ 0.2.0 (which shipped `phc2sys-gptp.service`):** nothing to do — the
  `postinst` stops and disables it for you.

- **Config file rename (0.3.x → 0.4.0):** the profile moved from
  `/etc/linuxptp/gPTP.cfg` to `/etc/linuxptp/gPTP-AVB.cfg`. The old conffile is
  removed on upgrade (`dpkg-maintscript-helper rm_conffile`); if you had local
  edits, dpkg preserves the old file as `*.dpkg-bak` — re-apply them to the new
  file.

## Configure

Edit `/etc/default/gptp` to change the interface (default `eth0`) or step
threshold (default `1.0` second):

    PTP_INTERFACE=end0
    STEP_THRESHOLD=1.0

Then restart the service:

    sudo systemctl restart gptp

`/etc/default/gptp` and `/etc/linuxptp/gPTP-AVB.cfg` are both dpkg conffiles, so
your edits survive upgrades (you'll be prompted on conflict).

**Do not add `phc2sys` to discipline `CLOCK_REALTIME` from this PHC** — that
re-couples the clocks and silently defeats the GPS-frequency media clock. Let
chrony own `CLOCK_REALTIME`.

## A second interface

An AVB entity on two networks (Milan v1.3 Section 8) is a gPTP end
station on each (8.3.4): one ptp4l per interface, each steering its own
NIC's PHC. `gptp.service` runs the one on `PTP_INTERFACE`; enable an
instance of the template for each further interface:

    sudo systemctl enable --now gptp@eth1

Each instance is its own ptp4l process, never a second port of the first:
two ports of one ptp4l would make it a boundary clock joining the two
networks. Its management sockets carry the interface name, so pmc reaches
it with `pmc -u -s /var/run/ptp4l-eth1 'GET PORT_DATA_SET'`.

An instance takes `STEP_THRESHOLD` from `/etc/default/gptp`, unless
`/etc/default/gptp-<interface>` (not shipped) sets its own. An instance
on the interface `gptp.service` already runs on is skipped (its
ExecCondition fails), since two ptp4l on one interface answer each
other's Pdelay and both fault.

The NIC needs hardware timestamps and a PHC, as `PTP_INTERFACE`'s does.

## Build

On Debian/Ubuntu with `build-essential debhelper devscripts lintian` installed:

    ./build.sh

The `.deb` lands in `deb-output/`.

If you're not on a Debian host, build in a container:

    scripts/container-build.sh

It builds a Debian builder image from `Containerfile` (once), mounts the
tree read-only, runs `dpkg-buildpackage`, and puts the `.deb`, `.buildinfo`
and `.changes` in `DEB_OUTPUT`, by default `deb-output/` in the directory
above this tree (the umbrella's `deb-output/` in an umbrella checkout; the
umbrella's `container-build.sh` runs this script). Environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `CONTAINER_ENGINE` | `podman` | container engine to run |
| `DEBIAN_VERSION` | `trixie` | Debian release of the builder image |
| `TARGET_PLATFORM` | `linux/arm64` | container platform; another architecture needs qemu-user-static registered |
| `DEB_OUTPUT` | `<parent>/deb-output` | where the package lands |

The package is `Architecture: all`, so the platform only picks the builder
image.

Or do it by hand in a throwaway Trixie container:

    podman run --rm -it -v "$PWD:/work" -w /work debian:trixie bash -c '
        apt-get update -qq &&
        apt-get install -y -qq build-essential debhelper devscripts lintian &&
        ./build.sh'

## License

GPL-2.0-or-later (matches `linuxptp` upstream). See `LICENSE`.
