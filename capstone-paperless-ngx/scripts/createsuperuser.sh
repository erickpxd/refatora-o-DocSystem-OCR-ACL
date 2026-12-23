#!/usr/bin/env bash
# Cria um superusuário (administrador) para acessar a UI web.
#
# Interativo (padrão):
#   ./scripts/createsuperuser.sh
# Não interativo (ex.: automação local). A senha é lida do ambiente e
# repassada ao contêiner sem aparecer na linha de comando:
#   ADMIN_USER=admin ADMIN_EMAIL=admin@example.com ADMIN_PASSWORD='...' \
#     ./scripts/createsuperuser.sh
set -Eeuo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"

require_docker
require_env
service_running webserver || die "webserver não está em execução. Inicie com: make up"

# O wrapper /usr/local/bin/createsuperuser da imagem já troca para o usuário
# 'paperless' (s6-setuidgid) e roda manage.py no diretório correto.
if [[ -n "${ADMIN_USER:-}" && -n "${ADMIN_PASSWORD:-}" ]]; then
  export DJANGO_SUPERUSER_PASSWORD="$ADMIN_PASSWORD"
  compose exec -T -e DJANGO_SUPERUSER_PASSWORD webserver \
    createsuperuser --noinput --username "$ADMIN_USER" --email "${ADMIN_EMAIL:-}"
else
  info "Informe usuário, e-mail (opcional) e senha do administrador."
  compose exec webserver createsuperuser
fi

ok "Superusuário criado. Faça login em $(local_base_url)"
