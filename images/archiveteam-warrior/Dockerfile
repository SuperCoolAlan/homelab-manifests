FROM atdr.meo.ws/archiveteam/warrior-dockerfile:latest@sha256:bf745f5437ba5b05140dc59517f9f6b43fcf6f46059a6c8753837b2cac6f1ceb

# Project installers apt-get these via sudo, which no_new_privs blocks; they skip the install when dpkg already has them.
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends ghostscript \
 && rm -rf /var/lib/apt/lists/*
USER 1000
