# linuxptp4avb

A Debian package that wraps the upstream `linuxptp` package with a ready-to-run
IEEE 802.1AS gPTP profile: a `gptp.service` systemd unit running `ptp4l`, a
companion `phc2sys-gptp.service` that syncs `CLOCK_REALTIME` to the
gPTP-locked PHC, a `gPTP.cfg` ptp4l configuration, and an `/etc/default/gptp`
EnvironmentFile so the interface and step threshold are configurable per
host.

> Portions of this repository were developed with assistance from Claude,
> an AI model by Anthropic. The underlying ptp4l and phc2sys binaries are
> upstream linuxptp under its own license; this repository contains my
> own Debian packaging and IEEE 802.1AS gPTP profile around them, with
> Claude assisting in refactoring and in validating the profile against
> 802.1AS. All architectural decisions, final implementations, and
> engineering judgments are my own, and any errors are mine alone.

## What it ships

| Path | Type | Notes |
|---|---|---|
| `/usr/lib/systemd/system/gptp.service`         | systemd unit | Runs `ptp4l -f /etc/linuxptp/gPTP.cfg`. Type=simple, restarts on failure. |
| `/usr/lib/systemd/system/phc2sys-gptp.service` | systemd unit | Runs `phc2sys -f /etc/linuxptp/gPTP.cfg -a -r`. `BindsTo=gptp.service` — follows ptp4l's lifecycle. |
| `/etc/linuxptp/gPTP.cfg`                       | conffile     | 802.1AS ptp4l configuration |
| `/etc/default/gptp`                            | conffile     | `PTP_INTERFACE`, `STEP_THRESHOLD` |

## Install

On a Debian Trixie (or compatible) host:

    sudo apt install ./deb-output/linuxptp4avb_0.2.0_all.deb

This automatically:

- pulls in `linuxptp` as a dependency,
- enables both `gptp.service` and `phc2sys-gptp.service`,
- starts both services.

The result: `ptp4l` locks the PHC to the gPTP grandmaster on the network,
and `phc2sys` then steers `CLOCK_REALTIME` (the system clock used by every
userspace program) from that PHC. End-to-end, the host's wall clock is
disciplined to whatever is upstream on the gPTP segment — a GPS-locked
TM2000B, for example.

## Migration from a hand-installed /etc/systemd/system/ptp4l.service

If you previously hand-installed `/etc/systemd/system/ptp4l.service`, remove it
**before** installing this package so two units don't race to drive `ptp4l` on
the same interface:

    sudo systemctl disable --now ptp4l
    sudo rm /etc/systemd/system/ptp4l.service
    sudo apt install ./linuxptp4avb_0.1.0_all.deb

## Configure

Edit `/etc/default/gptp` to change the interface (default `eth0`) or step
threshold (default `1.0` second):

    PTP_INTERFACE=end0
    STEP_THRESHOLD=1.0

Then restart the service:

    sudo systemctl restart gptp

`/etc/default/gptp` and `/etc/linuxptp/gPTP.cfg` are both dpkg conffiles, so
your edits survive package upgrades (you'll be prompted on conflict).

## Build

On Debian/Ubuntu with `build-essential debhelper devscripts lintian` installed:

    ./build.sh

The `.deb` lands in `deb-output/`.

If you're not on a Debian host, do the build inside a throwaway Trixie
container:

    podman run --rm -it -v "$PWD:/work" -w /work debian:trixie bash -c '
        apt-get update -qq &&
        apt-get install -y -qq build-essential debhelper devscripts lintian &&
        ./build.sh'

## License

GPL-2.0-or-later (matches `linuxptp` upstream). See `LICENSE`.
