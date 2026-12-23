#!/bin/bash

# Helper script for Azure WebJobs. Imports payment zones and permit areas from
# the Turku WFS. Intended to be scheduled monthly (NCRONTAB "0 0 3 1 * *"),
# only on the primary web app (the replica's database is read-only).
# Exits with a non-zero status on failure, which marks the WebJob run failed.
cd /parkkihub
./manage.py import_turku_wfs_areas -v 2
