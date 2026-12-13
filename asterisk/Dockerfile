# Asterisk 22 LTS built from the official source tarball.
# Ubuntu and Debian packages only offer Asterisk 20, so we build 22 ourselves.
# First build takes roughly 15-30 minutes on an older laptop; later starts are instant.
FROM debian:bookworm-slim AS build

ARG ASTERISK_VERSION=22.12.0
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates wget build-essential pkg-config bzip2 patch \
        libedit-dev libjansson-dev libxml2-dev libsqlite3-dev uuid-dev libssl-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /usr/src
RUN wget -q https://downloads.asterisk.org/pub/telephony/asterisk/releases/asterisk-${ASTERISK_VERSION}.tar.gz \
    && tar xzf asterisk-${ASTERISK_VERSION}.tar.gz \
    && rm asterisk-${ASTERISK_VERSION}.tar.gz \
    && mv asterisk-* asterisk

WORKDIR /usr/src/asterisk
# pjproject (the SIP stack behind chan_pjsip) is downloaded and built in-tree.
RUN ./configure --with-pjproject-bundled >/dev/null \
    && make menuselect.makeopts \
    && menuselect/menuselect --disable BUILD_NATIVE menuselect.makeopts \
    && make -j"$(nproc)" >/dev/null \
    && make install DESTDIR=/opt/asterisk >/dev/null \
    && make samples DESTDIR=/opt/asterisk >/dev/null
# /var/run is a symlink to /run in the final image, so a real var/run directory
# here would make the COPY below fail. The final stage recreates what's needed.
RUN rm -rf /opt/asterisk/var/run


FROM debian:bookworm-slim
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        libedit2 libjansson4 libxml2 libsqlite3-0 libuuid1 libssl3 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /opt/asterisk/ /
RUN ldconfig \
    && mkdir -p /var/run/asterisk /var/log/asterisk /var/spool/asterisk /var/lib/asterisk \
    && asterisk -V

# Run in the foreground. For a live console:  docker compose exec asterisk asterisk -rvvv
CMD ["asterisk", "-f", "-vvv"]
