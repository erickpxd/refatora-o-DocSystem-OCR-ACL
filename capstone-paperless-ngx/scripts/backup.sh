#!/usr/bin/env bash
# Backup pré-migração (docs/migration-runbook.md, passo 0.4).
# Grava em backups/<UTC>/ : banco (pg_dump), media + data do Paperless (tar),
# banco do Search Service (cópia consistente via API de backup do SQLite) e o
# manifesto do backfill, se existir. Somente leitura sobre a stack em execução.
#
#   BACKUP_DIR=/mnt/seguro ./scripts/backup.sh   # destino alternativo
#   BACKUP_SKIP_SEARCH=1 ./scripts/backup.sh     # sem o índice do Search
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

require_docker
require_env

modernized=(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE"
            -f "$PROJECT_ROOT/docker/docker-compose.modernized.yml")
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
dest="${BACKUP_DIR:-$PROJECT_ROOT/backups}/$stamp"
mkdir -p "$dest"
chmod 700 "$dest"

service_running db && service_running webserver \
  || die "db e webserver precisam estar em execução (make up)."

info "Banco do Paperless (pg_dump)"
compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' \
  > "$dest/paperless.pgdump"
[[ -s "$dest/paperless.pgdump" ]] || die "pg_dump gerou arquivo vazio."
ok "paperless.pgdump ($(du -h "$dest/paperless.pgdump" | cut -f1))"

info "Media e data do Paperless (tar)"
compose exec -T webserver tar -C /usr/src/paperless -czf - media data \
  > "$dest/paperless-media-data.tar.gz"
tar -tzf "$dest/paperless-media-data.tar.gz" >/dev/null \
  || die "tar de media/data ilegível."
ok "paperless-media-data.tar.gz ($(du -h "$dest/paperless-media-data.tar.gz" | cut -f1))"

if [[ -z "${BACKUP_SKIP_SEARCH:-}" ]]; then
  if "${modernized[@]}" ps --status running --quiet search-service | grep -q .; then
    info "Índice do Search Service (cópia consistente do SQLite)"
    "${modernized[@]}" exec -T search-service python3 -c "
import sqlite3
src = sqlite3.connect('file:/data/search.db?mode=ro', uri=True)
dst = sqlite3.connect('/tmp/search-backup.db')
src.backup(dst); dst.close(); src.close()"
    "${modernized[@]}" exec -T search-service cat /tmp/search-backup.db > "$dest/search.db"
    "${modernized[@]}" exec -T search-service rm -f /tmp/search-backup.db
    ok "search.db ($(du -h "$dest/search.db" | cut -f1))"
  else
    warn "search-service não está em execução; índice do Search fora do backup."
  fi
fi

if [[ -f "$PROJECT_ROOT/migration/search-backfill-manifest.jsonl" ]]; then
  cp "$PROJECT_ROOT/migration/search-backfill-manifest.jsonl" "$dest/"
  ok "manifesto do backfill copiado"
fi

( cd "$dest" && sha256sum -- * > SHA256SUMS )
ok "Backup completo em $dest"
printf 'Restauração: docs/migration-runbook.md, seção "Restaurar um backup".\n'
