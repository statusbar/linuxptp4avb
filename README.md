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
- The tree also builds a variant of Debian's `linuxptp` package: Debian's
  source with patches that add ptp4l options the profile sets. It installs
  in place of Debian's package. See [The linuxptp variant](#the-linuxptp-variant).
- `bench/run.sh` tests the profile's Pdelay and grandmaster behaviour on a
  veth pair, in a container. See [Bench](#bench).
- ptp4l steers only the network card's clock (the PHC). The system clock is
  left to the NTP daemon this package depends on (chrony), and no phc2sys
  runs.

Build with `scripts/container-build.sh` under podman, or with `./build.sh`
and `linuxptp/build.sh` on Debian. Install both packages with one
`sudo apt install ./deb-output/linuxptp_<ver>_<arch>.deb ./deb-output/linuxptp4avb_<ver>_all.deb`.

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

The profile sets `clock_class_threshold 255`. ptp4l ignores an Announce
whose grandmaster clock class is above that threshold, 248 by default,
before its BMCA compares anything, and IEEE 802.1AS has no such limit: a
grandmaster with a better priority1 is selected whatever its clock class.
Stock ptp4l refuses a value above 248;
[the linuxptp variant](#the-linuxptp-variant) takes it.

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

asCapable drops at the third Pdelay_Req in a row without a valid response
(`allowedLostResponses 2`; ptp4l acts when the count exceeds the value).
Late responses, inside the request interval, are not lost.

On a link where more than one port answers a Pdelay_Req, Milan v1.3
4.2.6.2.5 has the port stop sending Pdelay_Req after three such requests in
a row, for 5 minutes or until the link toggles. Three settings give that:

- `pdelay_multiple_resp_limit 3`: at the third such request ptp4l raises
  its bad-peer-network fault.
- `fault_badpeernet_interval 300`: the faulted port sends nothing for
  300 s. A link down and up starts it again sooner.
- `pdelay_multiple_resp_tolerated 1`: until the third, the port stays
  asCapable. The first response to a request is the one that counts and a
  further one is only counted, also when it comes after the first one's
  follow-up.

The first and third are options of [the linuxptp variant](#the-linuxptp-variant).
Stock ptp4l 4.2 ties the count to `allowedLostResponses`, drops asCapable
for about 3 s at one doubled exchange, and faults the port for 16 s at a
second response that arrives after the first one's follow-up.

### Why gptp.service starts after network.target

ptp4l needs its link, not an IP address, so the unit orders after
`network.target`. It used to order after `network-online.target`, and on a
link with no DHCP server (a cable straight to a computer) that target waits
out NetworkManager-wait-online: in one boot test ptp4l started 119 s after
NetworkManager. If the interface is not there yet when ptp4l starts,
`Restart=on-failure` (every 2 s) retries until it is.

### PHY latency is not corrected

`gPTP-AVB.cfg` sets neither `ingressLatency` nor `egressLatency`, and ptp4l
takes one fixed pair for a port whatever speed the link negotiates. Against a
100BASE-TX peer the uncorrected path delay was measured at the 900 ns limit
on a one metre cable. [docs/PHY_LATENCY.md](docs/PHY_LATENCY.md) has the
measurements, why the latency changes with the link speed, and what could be
done.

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

`Depends:` `linuxptp` 4.2 or later (the `ptp4l` binary), `linuxptp-statusbar`
(which only [the linuxptp variant](#the-linuxptp-variant) provides) and
`chrony` (disciplines `CLOCK_REALTIME` from GPS).

## Install

On a Debian Trixie (or compatible) host:

    sudo apt install ./deb-output/linuxptp_<ver>_<arch>.deb \
                     ./deb-output/linuxptp4avb_<ver>_all.deb

This automatically:

- replaces Debian's `linuxptp`, if installed, with the variant,
- pulls in `chrony` as a dependency,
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

## The linuxptp variant

Some things Milan, IEEE 802.1AS and the Avnu gPTP test plan ask of a port
cannot be had from ptp4l 4.2 by configuration (see
[Lost and multiple Pdelay responses](#lost-and-multiple-pdelay-responses)
and [Grandmaster capable](#grandmaster-capable)). `linuxptp/patches` adds
them as options, each off by default, so a ptp4l run without them in its
configuration behaves as Debian's does.

| Option | Default | With it set |
|---|---|---|
| `pdelay_multiple_resp_limit N` | 0 | the bad-peer-network fault comes at the Nth Pdelay_Req in a row answered more than once; with 0 it comes when the count exceeds `allowedLostResponses` |
| `clock_class_threshold` up to 255 | 248 | stock ptp4l refuses a value above 248; with 255 no Announce is ignored for its grandmaster's clock class |
| `pdelay_multiple_resp_tolerated 1` | 0 | the first response to a request counts and a further one is only counted; a response from a port other than the known peer is held back until the next request, and is a lost response if the known peer answered too, a changed neighbour if it was alone |

`linuxptp/build.sh` builds the package from Debian's own source package:

- The source is `linuxptp` at the version in `linuxptp/variant.conf`
  (4.2-1), fetched with `apt-get source`.
- Each file of `linuxptp/patches` becomes a quilt patch of that package.
- The version gets a local suffix, with the `VARIANT` number of
  `linuxptp/variant.conf`: 4.2-1 becomes `4.2-1+statusbar3`. That sorts
  above Debian's builds and stable updates of 4.2-1 and below 4.2-2.
- The control file gets `Provides: linuxptp-statusbar (= 3)`.

The binary package is still named `linuxptp`. Whatever depends on
`linuxptp`, with or without a version, is satisfied by it, and it takes
the place of Debian's package on install. linuxptp4avb depends on
`linuxptp-statusbar`, so apt will not put Debian's package back under a
profile it cannot read: ptp4l refuses a configuration with an option it
does not know.

When Debian moves to a new linuxptp, set `DEBIAN_LINUXPTP` in
`linuxptp/variant.conf`, refresh the patches against the new source and
rebuild. When a patch adds an option the profile comes to use, raise
`VARIANT` and the dependency in `debian/control` together.

The patches are under linuxptp's licence, GPL-2.0-or-later, as this tree is.

## Bench

`bench/run.sh` tests what the profile asks of ptp4l, with no hardware. In a
container it makes a veth pair, runs ptp4l with the profile and software
timestamps on one end, and runs a test station (`bench/pdelay_bench.py`) on
the other. The station answers Pdelay as a link partner would and, on
demand, loses, spoils, delays or doubles the responses, or plays a
grandmaster one hop away. It records what the port sends and judges it.
Nothing touches the host's network or clocks.

    scripts/container-build.sh      # the linuxptp variant, once
    bench/run.sh                    # all groups, about 13 minutes
    bench/run.sh gm lost            # some groups
    bench/run.sh --stock            # Debian's ptp4l, for comparison

The variant package must be for the host's architecture
(`TARGET_PLATFORM=linux/amd64 scripts/container-build.sh` on an x86 host).
Results and ptp4l's logs go to `bench/out/`. The exit status is 0 when
every case passed.

| Group | Cases | After |
|---|---|---|
| `lost` | Announce goes on through 1 and 2 responses in a row that are lost, lack their follow-up or name the wrong requesting clock, and stops at 3; responses 400 ms late never stop it | Avnu gPTP test plan 15.3, 15.4 part A; Milan v1.3 4.2.6.2.6 |
| `gm` | a grandmaster with priority1 200 is taken, at clock class 248 and at 255 | IEEE 802.1AS BMCA |
| `multi` | Announce goes on through 1 and 2 requests answered twice, in four orders of the responses and the follow-up; Pdelay_Req ceases at the third, stays off 5 minutes, and resumes at a link toggle; the same response twice counts; a changed neighbour is taken | Avnu gPTP test plan 15.7 part A, 18.1; Milan v1.3 4.2.6.2.5 |

Every run also checks that the port's messages carry the header of an IEEE
802.1AS-2011 device.

With `--stock` the profile is run without the options only the variant
knows. Debian's ptp4l 4.2 then fails the clock class 255 case and the
one-and-two-doubled cases of `multi`, and passes the rest. That is the
difference the patches make.

The bench proves ptp4l's logic. It says nothing about timing: the
timestamps are software ones, and the neighbour delay threshold is lifted
for the run.

## Build

On Debian/Ubuntu with `build-essential debhelper dh-exec devscripts lintian`
installed, and a `deb-src` entry in the apt sources:

    ./build.sh
    linuxptp/build.sh

The `.deb` files land in `deb-output/`.

If you're not on a Debian host, build in a container:

    scripts/container-build.sh

It builds a Debian builder image from `Containerfile` (once), which also
fetches Debian's linuxptp source. It mounts the tree read-only, builds
linuxptp4avb and the linuxptp variant, and puts each `.deb`, `.buildinfo`
and `.changes` in `DEB_OUTPUT`, by default `deb-output/` in the directory
above this tree (the umbrella's `deb-output/` in an umbrella checkout; the
umbrella's `scripts/container-build.sh` runs this script). Environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `CONTAINER_ENGINE` | `podman` | container engine to run |
| `DEBIAN_VERSION` | `trixie` | Debian release of the builder image |
| `TARGET_PLATFORM` | `linux/arm64` | container platform; another architecture needs qemu-user-static registered |
| `DEB_OUTPUT` | `<parent>/deb-output` | where the packages land |

linuxptp4avb is `Architecture: all`. The linuxptp variant is compiled for
the target platform.

Or do it by hand in a throwaway Trixie container:

    podman run --rm -it -v "$PWD:/work" -w /work debian:trixie bash -c '
        apt-get update -qq &&
        apt-get install -y -qq build-essential debhelper devscripts lintian &&
        ./build.sh'

That builds linuxptp4avb alone.

## License

GPL-2.0-or-later (matches `linuxptp` upstream). See `LICENSE`.
