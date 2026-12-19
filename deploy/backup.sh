#!/bin/sh
# Daily encrypted backup of PostgreSQL + uploads. Cron example:
#   15 3 * * * cd /opt/fidelia/deploy && ./backup.sh >> /var/log/fidelia-backup.log 2>&1
# Requires BACKUP_DIR and BACKUP_PASSPHRASE (gpg symmetric). Keeps 14 days locally; copy offsite (S3/rclone).
set -eu
: "${BACKUP_DIR:?}" "${BACKUP_PASSPHRASE:?}"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$BACKUP_DIR"
docker compose exec -T postgres pg_dump -U postgres -Fc fidelia \
  | gpg --batch --yes --pinentry-mode loopback --passphrase "$BACKUP_PASSPHRASE" -c -o "$BACKUP_DIR/db-$STAMP.dump.gpg"
docker compose run --rm -T --no-deps --entrypoint tar api -C /data -cz uploads \
  | gpg --batch --yes --pinentry-mode loopback --passphrase "$BACKUP_PASSPHRASE" -c -o "$BACKUP_DIR/uploads-$STAMP.tgz.gpg"
find "$BACKUP_DIR" -name '*.gpg' -mtime +14 -delete
echo "backup ok $STAMP"
# Restore: gpg -d db-XXX.dump.gpg | docker compose exec -T postgres pg_restore -U postgres -d fidelia --clean
