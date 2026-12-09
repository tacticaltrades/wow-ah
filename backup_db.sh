#!/bin/zsh
# Nightly safety copy of ah.db to iCloud Drive, keeping the newest 7.
# Uses SQLite's online backup so the copy is consistent even if the collector is writing.
set -u
SRC=/Users/tomtay/wow-ah/ah.db
DEST="$HOME/Library/Mobile Documents/com~apple~CloudDocs/wow-ah-backups"
LOG=/Users/tomtay/wow-ah/backup.log
STAMP=$(date '+%Y-%m-%d')
TMP=$(mktemp -d)
mkdir -p "$DEST"
if /usr/bin/sqlite3 "$SRC" ".timeout 60000" ".backup '$TMP/ah.db'" \
   && [[ "$(/usr/bin/sqlite3 "$TMP/ah.db" 'PRAGMA integrity_check;')" == "ok" ]] \
   && /usr/bin/gzip -c "$TMP/ah.db" > "$DEST/ah-$STAMP.db.gz.part" \
   && mv "$DEST/ah-$STAMP.db.gz.part" "$DEST/ah-$STAMP.db.gz"; then
  ls -1t "$DEST"/ah-*.db.gz | tail -n +8 | while read f; do rm -f "$f"; done
  echo "$(date '+%Y-%m-%d %H:%M') OK $(du -h "$DEST/ah-$STAMP.db.gz" | cut -f1) -> $DEST" >> $LOG
else
  rm -f "$DEST/ah-$STAMP.db.gz.part"
  echo "$(date '+%Y-%m-%d %H:%M') FAILED backup" >> $LOG
fi
rm -rf "$TMP"
