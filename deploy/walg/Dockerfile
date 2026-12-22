# SPDX-License-Identifier: AGPL-3.0-or-later
#
# WAL-G for the optional backup profile of Tutti (compose.backup.yaml, #142): continuous WAL
# archive and base backups of the Postgres of the Compose into S3-compatible storage, restore to a
# point in time and a check of the restore. Built locally by Compose, nothing is published.
#
# WAL-G publishes no image, and its release binaries link against glibc, so they do not run in
# pgautoupgrade's Alpine image. The binary is therefore built here from the tagged source,
# statically (CGO off): it runs in this image, and the service walg-install copies it into a
# volume that the db container mounts for archive_command and restore_command. Without CGO the
# compressions brotli, lzo and libsodium are missing; lz4, zstd and lzma remain.

# Pinned like every base image; a new version of WAL-G changes WALG_VERSION and WALG_SHA256
ARG GO_IMAGE=golang:1.27.4-alpine3.24
ARG ALPINE_IMAGE=alpine:3.24.4

FROM ${GO_IMAGE} AS build
# Release tag of https://github.com/wal-g/wal-g and the SHA-256 of its source archive
ARG WALG_VERSION=v3.0.10
ARG WALG_SHA256=e7ad190500da1eb7cc7fdbe7e86543ce5b884992e99491042c5b2592caacf5fe
WORKDIR /src
# The archive is checked before anything of it runs. The build tags leave out the gRPC modules,
# which Postgres does not need and which need CGO; -trimpath and -s -w keep build paths and debug
# symbols out of the binary.
RUN wget -q -O walg.tar.gz "https://github.com/wal-g/wal-g/archive/refs/tags/${WALG_VERSION}.tar.gz" \
 && echo "${WALG_SHA256}  walg.tar.gz" | sha256sum -c - \
 && tar -xzf walg.tar.gz --strip-components=1 \
 && rm walg.tar.gz \
 && CGO_ENABLED=0 go build -trimpath -tags "disable_grpc_modules grpcnotrace" \
      -ldflags "-s -w" -o /wal-g ./main/pg \
 && /wal-g --version

FROM ${ALPINE_IMAGE}
# Same user and group ids as the postgres user of the Alpine images of Postgres (70), so the
# backup service can read the data directory and the restore writes files the database owns.
# /opt/walg is the mount point of the volume walg-install fills; owned by that user, so a new
# volume takes over the ownership and the copy needs no root.
# jq reads the age of the newest backup from "wal-g backup-list --json" (backup.sh)
RUN apk add --no-cache jq \
 && addgroup -g 70 -S postgres \
 && adduser -u 70 -S -D -H -G postgres -h /var/lib/postgresql postgres \
 && mkdir /opt/walg \
 && chown 70:70 /opt/walg
COPY --from=build /wal-g /usr/local/bin/wal-g
COPY --chmod=0755 install.sh backup.sh restore.sh restore-check-db.sh recovery.sh /usr/local/bin/

USER 70:70
CMD ["backup.sh"]

# Build metadata; empty for local builds, a published build fills them in. The scripts are
# AGPL-3.0-or-later like Tutti, WAL-G itself is Apache-2.0
ARG VERSION=""
ARG REVISION=""
ARG CREATED=""
ARG SOURCE=""

LABEL org.opencontainers.image.title="tutti-walg" \
      org.opencontainers.image.description="WAL-G with scripts for continuous backup, point-in-time restore and restore checks of a Postgres in Docker Compose" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.source="${SOURCE}" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later AND Apache-2.0"
