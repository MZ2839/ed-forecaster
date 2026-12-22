#!/bin/sh
# Daily backup: a dump of the database and a copy of every raw file.
# Keeps 14 days of backups. They sit on the same disk as the data, so also
# copy them off the server (see the README).
set -eu
cd "$(dirname "$0")"

BACKUP_DIR="${BACKUP_DIR:-backups}"
DATA_DIR="${DATA_DIR:-data}"
DATABASE_URL="${DATABASE_URL:-dbname=ed_forecaster}"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$BACKUP_DIR"
rm -f "$BACKUP_DIR"/*.tmp  # left behind by a backup that failed

# Write to .tmp and rename only when finished, so a backup that fails half way
# never looks like a good one. set -e stops the script at the first failure.
pg_dump --format=custom --file="$BACKUP_DIR/db-$stamp.dump.tmp" "$DATABASE_URL"
mv "$BACKUP_DIR/db-$stamp.dump.tmp" "$BACKUP_DIR/db-$stamp.dump"
# GNU tar exits 1 when a file changed while it was being read (a collection
# landing mid-backup); the archive is still good. 2 means it really failed.
tar -czf "$BACKUP_DIR/raw-$stamp.tar.gz.tmp" -C "$DATA_DIR" raw || [ $? -eq 1 ]
mv "$BACKUP_DIR/raw-$stamp.tar.gz.tmp" "$BACKUP_DIR/raw-$stamp.tar.gz"

find "$BACKUP_DIR" -name 'db-*.dump' -mtime +14 -delete
find "$BACKUP_DIR" -name 'raw-*.tar.gz' -mtime +14 -delete
echo "backed up to $BACKUP_DIR/db-$stamp.dump and $BACKUP_DIR/raw-$stamp.tar.gz"
