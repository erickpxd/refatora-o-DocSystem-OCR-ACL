#!/usr/bin/env bash
# Prepara o ambiente local: valida pré-requisitos, cria o .env com segredos
# aleatórios (sem sobrescrever um .env existente), valida o compose e baixa
# as imagens. Idempotente: pode ser executado quantas vezes for preciso.
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

require_docker

mkdir -p "$PROJECT_ROOT/consume" "$PROJECT_ROOT/export"

random_hex() { od -An -N"$1" -tx1 /dev/urandom | tr -d ' \n'; }

if [[ ! -f "$ENV_FILE" ]]; then
  cp "$ENV_EXAMPLE" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  sed -i "s/^PAPERLESS_DBPASS=.*/PAPERLESS_DBPASS=$(random_hex 24)/" "$ENV_FILE"
  sed -i "s/^PAPERLESS_SECRET_KEY=.*/PAPERLESS_SECRET_KEY=$(random_hex 48)/" "$ENV_FILE"
  sed -i "s/^OCR_SERVICE_TOKEN=.*/OCR_SERVICE_TOKEN=$(random_hex 32)/" "$ENV_FILE"
  sed -i "s/^SEARCH_SERVICE_TOKEN=.*/SEARCH_SERVICE_TOKEN=$(random_hex 32)/" "$ENV_FILE"
  # Alinha o dono dos arquivos criados pelo contêiner ao usuário do host.
  sed -i "s/^USERMAP_UID=.*/USERMAP_UID=$(id -u)/" "$ENV_FILE"
  sed -i "s/^USERMAP_GID=.*/USERMAP_GID=$(id -g)/" "$ENV_FILE"
  ok ".env criado com segredos aleatórios (permissão 600). Não o versione nem compartilhe."
else
  ok ".env existente preservado."
fi

# Migração não destrutiva para ambientes criados antes do Search Service.
if ! grep -q '^SEARCH_SERVICE_TOKEN=' "$ENV_FILE"; then
  printf '\nSEARCH_SERVICE_TOKEN=%s\n' "$(random_hex 32)" >> "$ENV_FILE"
  ok "Token do Search Service adicionado ao .env existente."
fi

# Migração: substitui segredos de exemplo (change-me*) por valores aleatórios.
if grep -qE '^PAPERLESS_SECRET_KEY=change-me' "$ENV_FILE"; then
  sed -i "s/^PAPERLESS_SECRET_KEY=.*/PAPERLESS_SECRET_KEY=$(random_hex 48)/" "$ENV_FILE"
  ok "PAPERLESS_SECRET_KEY de exemplo substituído por valor aleatório."
fi
if grep -qE '^PAPERLESS_DBPASS=change-me' "$ENV_FILE"; then
  sed -i "s/^PAPERLESS_DBPASS=.*/PAPERLESS_DBPASS=$(random_hex 24)/" "$ENV_FILE"
  ok "PAPERLESS_DBPASS de exemplo substituído por valor aleatório."
fi
if grep -qE '^OCR_SERVICE_TOKEN=change-me' "$ENV_FILE"; then
  sed -i "s/^OCR_SERVICE_TOKEN=.*/OCR_SERVICE_TOKEN=$(random_hex 32)/" "$ENV_FILE"
  ok "OCR_SERVICE_TOKEN de exemplo substituído por valor aleatório."
fi

# Impede subir o ambiente com os valores de exemplo.
if grep -qE '^(PAPERLESS_DBPASS|PAPERLESS_SECRET_KEY|OCR_SERVICE_TOKEN|SEARCH_SERVICE_TOKEN)=change-me' "$ENV_FILE"; then
  die "O .env ainda contém segredos de exemplo (change-me-*). Remova-o e rode o setup de novo."
fi

info "Validando docker/docker-compose.yml..."
compose config --quiet
ok "Configuração do Compose válida."

info "Baixando imagens (pode levar alguns minutos na primeira vez)..."
compose pull --quiet
ok "Imagens disponíveis."

port="$(config_value PAPERLESS_PORT 8000)"
if port_in_use "$port" && ! service_running webserver; then
  warn "A porta $port já está em uso por outro processo."
  warn "Defina outra em PAPERLESS_PORT e PAPERLESS_URL no .env antes de 'make up'."
fi

ok "Preparação concluída. Próximo passo: make up (ou ./scripts/start.sh)"
