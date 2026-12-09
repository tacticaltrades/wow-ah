#!/usr/bin/env bash
# Keeps ah.db in the "db" GitHub release (too big for git: >100 MB).
#   ci/db.sh download        newest ah-*.db.gz -> ./ah.db
#   ci/db.sh upload          ./ah.db -> ah-<UTC stamp>.db.gz, then prune to the newest 3
#   ci/db.sh backup          ./ah.db -> backup-<UTC date>.db.gz, then prune to the newest 7
# A new copy is always uploaded before any old one is deleted, so a failed upload never loses data.
set -euo pipefail
TAG=db
cd "$(dirname "$0")/.."

assets() { gh release view "$TAG" --json assets --jq '.assets[].name' | grep -E "^$1-.*\.db\.gz$" | sort || true; }

check() {
  [[ "$(sqlite3 ah.db 'PRAGMA integrity_check;')" == "ok" ]] || { echo "ah.db failed integrity check" >&2; exit 1; }
}

push() {  # prefix keep
  local name="$1-$(date -u +%Y%m%dT%H%M%SZ).db.gz"
  check
  gzip -c ah.db > "/tmp/$name"
  gh release upload "$TAG" "/tmp/$name"
  rm -f "/tmp/$name"
  assets "$1" | head -n -"$2" | while read -r old; do gh release delete-asset "$TAG" "$old" -y; done
  echo "uploaded $name"
}

case "${1:-}" in
  download)
    newest=$(assets ah | tail -n 1)
    [[ -n "$newest" ]] || { echo "no ah-*.db.gz in release $TAG" >&2; exit 1; }
    gh release download "$TAG" --pattern "$newest" --dir /tmp --clobber
    gunzip -c "/tmp/$newest" > ah.db
    rm -f "/tmp/$newest"
    check
    echo "downloaded $newest ($(du -h ah.db | cut -f1))"
    ;;
  upload) push ah 3 ;;
  backup) push backup 7 ;;
  *) echo "usage: $0 download|upload|backup" >&2; exit 2 ;;
esac
