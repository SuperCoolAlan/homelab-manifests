FROM atdr.meo.ws/archiveteam/warrior-dockerfile:latest@sha256:5bd365a81be65760e98bdd72ad5fee4eeb06c756eac50ef39fba6d6120c117b7

# Project installers apt-get these via sudo, which no_new_privs blocks; they skip the install when dpkg already has them.
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends ghostscript \
 && rm -rf /var/lib/apt/lists/*
USER 1000
