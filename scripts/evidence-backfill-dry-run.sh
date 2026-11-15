#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE=(
  docker compose
  --env-file "$PROJECT_ROOT/.env"
  -f "$PROJECT_ROOT/docker/docker-compose.yml"
  -f "$PROJECT_ROOT/docker/docker-compose.modernized.yml"
)

cleanup() {
  "${COMPOSE[@]}" exec -T webserver python manage.py shell -c '
from django.contrib.auth import get_user_model
get_user_model().objects.filter(username="sd6_backfill_evidence").delete()
' >/dev/null || true
}
trap cleanup EXIT

api_token="$("${COMPOSE[@]}" exec -T webserver python manage.py shell -c '
from django.contrib.auth import get_user_model
from rest_framework.authtoken.models import Token
user, _ = get_user_model().objects.get_or_create(username="sd6_backfill_evidence")
user.is_active = True
user.is_staff = True
user.is_superuser = True
user.save()
print(Token.objects.get_or_create(user=user)[0].key)
' | tail -1)"

echo '$ make search-backfill-dry-run  # token técnico injetado sem exibição'
PAPERLESS_API_TOKEN="$api_token" "${COMPOSE[@]}" --profile tools run \
  --rm --no-deps search-backfill
