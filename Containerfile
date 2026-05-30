# Debian builder image for the linuxptp4avb data package.
#
# Pure debhelper build — no C/C++ toolchain needed, since this package
# ships only systemd units, ptp4l config, and an EnvironmentFile.
ARG DEBIAN_VERSION=trixie
FROM docker.io/library/debian:${DEBIAN_VERSION}

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential debhelper dpkg-dev ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /work
