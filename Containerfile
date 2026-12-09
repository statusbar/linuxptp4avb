# Debian builder image for the linuxptp4avb packages.
#
# linuxptp4avb itself is a pure debhelper build: systemd units, the ptp4l
# profile and an EnvironmentFile. The statusbar variant of Debian's linuxptp
# (linuxptp/build.sh) is C, built from Debian's source package, which is
# fetched here so that the build itself needs no network.
ARG DEBIAN_VERSION=trixie
FROM docker.io/library/debian:${DEBIAN_VERSION}

ARG DEBIAN_LINUXPTP=4.2-1

RUN sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
    build-essential debhelper dh-exec dpkg-dev ca-certificates \
    && mkdir -p /usr/src/linuxptp-debian && cd /usr/src/linuxptp-debian \
    && apt-get source --download-only "linuxptp=${DEBIAN_LINUXPTP}" \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /work
