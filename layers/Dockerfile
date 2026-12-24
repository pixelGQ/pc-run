# Where the layers are built: the guest's Ubuntu with the tools the recipes call. The recipes run in it as the user
# "builder", who can write the folders below and nothing else. Its home has the path of a job's home in the guest.
# The address of the image is its content, so nobody can put another one there. The packages that apt takes below are Ubuntu's newest.
# A newer image: docker buildx imagetools inspect ubuntu:24.04 shows the digest, and the next --layer builds from it.
FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09
ARG GUEST_HOME=/home/runner
RUN apt-get update -q \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
        ca-certificates curl git python3 python3-venv unzip xz-utils \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 61000 builder && useradd -u 61000 -g 61000 -d "$GUEST_HOME" -m -s /bin/bash builder \
    && install -d -o builder -g builder /in /out /opt/env
USER builder
ENV HOME=$GUEST_HOME LC_ALL=C.UTF-8
