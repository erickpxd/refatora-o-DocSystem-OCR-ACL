#!/usr/bin/env bash
# Verificação de saúde ponta a ponta da stack (US-01).
# Vai além do `docker compose ps`: testa HTTP a partir do host, o worker
# Celery, o banco, o broker e, se ativos, Tika e Gotenberg.
# Retorna código != 0 se qualquer verificação obrigatória falhar (útil em CI).
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

require_docker
require_env

failures=0
check() {
  local label="$1"; shift
  if "$@" >/dev/null 2>&1; then ok "$label"; else fail "$label"; failures=$((failures + 1)); fi
}

container_health() {
  local id state health
  id="$(compose ps --all --quiet "$1" 2>/dev/null)"
  [[ -n "$id" ]] || { printf 'ausente'; return; }
  state="$(docker inspect --format '{{.State.Status}}' "$id")"
  health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}sem-healthcheck{{end}}' "$id")"
  printf '%s/%s' "$state" "$health"
}

printf '\n%s1. Contêineres%s\n' "$C_BOLD" "$C_RESET"
for svc in broker db webserver; do
  status="$(container_health "$svc")"
  if [[ "$status" == "running/healthy" ]]; then ok "$svc ($status)"
  else fail "$svc ($status)"; failures=$((failures + 1)); fi
done

if ! service_running webserver; then
  die "webserver não está em execução. Inicie com: make up"
fi

base_url="$(local_base_url)"
printf '\n%s2. Aplicação (a partir do host)%s\n' "$C_BOLD" "$C_RESET"
check "UI respondendo em $base_url/accounts/login/ (HTTP 200)" \
  curl -fsS --max-time 5 -o /dev/null "$base_url/accounts/login/"
api_code="$(curl -s --max-time 5 -o /dev/null -w '%{http_code}' "$base_url/api/documents/" || true)"
if [[ "$api_code" == "401" || "$api_code" == "403" ]]; then
  ok "API REST exige autenticação ($base_url/api/documents/ -> HTTP $api_code)"
else
  fail "API REST retornou HTTP $api_code (esperado 401/403)"; failures=$((failures + 1))
fi

printf '\n%s3. Dependências internas%s\n' "$C_BOLD" "$C_RESET"
db_ready()     { compose exec -T db sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'; }
broker_ping()  { compose exec -T broker valkey-cli ping | grep -q PONG; }
# Executa como 'paperless' para não criar arquivos de log com dono root.
celery_ping()  {
  compose exec -T --user paperless webserver \
    celery --app paperless status | grep "OK" >/dev/null
}
check "PostgreSQL aceita conexões (pg_isready)" db_ready
check "Valkey responde PONG" broker_ping
check "Worker Celery responde ao ping (processa OCR/consumo)" celery_ping

if service_running tika || service_running gotenberg; then
  printf '\n%s4. Perfil office%s\n' "$C_BOLD" "$C_RESET"
  check "Tika acessível pelo webserver" \
    compose exec -T webserver curl -fs --max-time 5 http://tika:9998/version
  check "Gotenberg acessível pelo webserver" \
    compose exec -T webserver curl -fs --max-time 5 http://gotenberg:3000/health
fi

echo
if (( failures > 0 )); then
  die "$failures verificação(ões) falharam. Diagnóstico: make logs SERVICE=<serviço>"
fi
ok "Ambiente saudável. Acesse $base_url"
