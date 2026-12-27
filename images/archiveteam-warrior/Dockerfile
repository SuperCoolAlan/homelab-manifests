FROM atdr.meo.ws/archiveteam/warrior-dockerfile:latest@sha256:5f026fbbf17917f3e761aba3917274db97f4ee4c4bb9e825a027c8f09f39b7fc

# Project installers apt-get these via sudo, which no_new_privs blocks; they skip the install when dpkg already has them.
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends ghostscript \
 && rm -rf /var/lib/apt/lists/*
USER 1000
