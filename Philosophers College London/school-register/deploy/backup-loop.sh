#!/bin/sh
# Backup sidecar: runs scripts/backup.sh at start and then every BACKUP_INTERVAL_HOURS (default 24).
set -eu
apk add --no-cache bash coreutils findutils >/dev/null
while true; do
  bash /scripts/backup.sh || echo "Backup failed at $(date -u)" >&2
  sleep $(( ${BACKUP_INTERVAL_HOURS:-24} * 3600 ))
done
