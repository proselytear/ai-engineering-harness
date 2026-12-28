ARG BD_SOURCE=online
FROM scratch AS dl-amd64
ADD --checksum=sha256:aa15ed0645ad56ccccfb152d636c88877a3b8715c5c0c4a517da72dab0b81c5d https://github.com/steveyegge/beads/releases/download/v1.4.0/beads_1.4.0_linux_amd64.tar.gz /beads.tgz

FROM scratch AS dl-arm64
ADD --checksum=sha256:aeeb3adf3bec5d6d85a682d6e45db42f674d0f874e4dd17b8cc75047dd233ad0 https://github.com/steveyegge/beads/releases/download/v1.4.0/beads_1.4.0_linux_arm64.tar.gz /beads.tgz

FROM dl-${TARGETARCH} AS online
FROM scratch AS local
COPY .build-cache/beads.tgz /beads.tgz
FROM ${BD_SOURCE} AS archive
FROM python:3.12.10-slim-bookworm AS release
COPY --from=archive /beads.tgz /tmp/
ARG TARGETARCH
RUN set -eu; \
    case "$TARGETARCH" in \
      amd64) checksum=aa15ed0645ad56ccccfb152d636c88877a3b8715c5c0c4a517da72dab0b81c5d ;; \
      arm64) checksum=aeeb3adf3bec5d6d85a682d6e45db42f674d0f874e4dd17b8cc75047dd233ad0 ;; \
      *) echo "Use linux/amd64 or linux/arm64" >&2; exit 1 ;; \
    esac; \
    echo "$checksum  /tmp/beads.tgz" | sha256sum -c -; \
    tar -C /tmp -xzf /tmp/beads.tgz bd

FROM nousresearch/hermes-agent@sha256:31757ca295c4f050a47c2712bf9f2dcb5bc5d0ce3478c9709aa730d81388638b
COPY --from=release /tmp/bd /usr/local/bin/bd
COPY --chmod=755 board /usr/local/bin/board
COPY agent_demo.py /usr/local/bin/
RUN mkdir -p /workspace && chown hermes:hermes /workspace
USER hermes
WORKDIR /workspace
ENTRYPOINT ["/usr/local/bin/board"]
