#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE=(
  docker compose
  --env-file "$PROJECT_ROOT/.env"
  -f "$PROJECT_ROOT/docker/docker-compose.yml"
  -f "$PROJECT_ROOT/docker/docker-compose.modernized.yml"
)

temp_dir="$(mktemp -d)"
test_password="$(openssl rand -hex 18)"

cleanup() {
  "${COMPOSE[@]}" exec -T webserver python manage.py shell -c '
from django.contrib.auth import get_user_model
get_user_model().objects.filter(username="sd6_evidence").delete()
' >/dev/null || true
  rm -rf "$temp_dir"
}
trap cleanup EXIT

"${COMPOSE[@]}" exec -T -e TEST_PASSWORD="$test_password" webserver \
  python manage.py shell -c '
import os
from django.contrib.auth import get_user_model
user, _ = get_user_model().objects.get_or_create(username="sd6_evidence")
user.is_staff = True
user.is_superuser = True
user.is_active = True
user.set_password(os.environ["TEST_PASSWORD"])
user.save()
' >/dev/null

base_url="http://127.0.0.1:8000"
auth="sd6_evidence:$test_password"

status_200="$(curl -sS -o "$temp_dir/200.json" -w '%{http_code}' -u "$auth" "$base_url/api/documents/")"
status_401="$(curl -sS -o "$temp_dir/401.json" -w '%{http_code}' "$base_url/api/documents/")"
status_400="$(curl -sS -o "$temp_dir/400.json" -w '%{http_code}' -u "$auth" \
  -H 'Content-Type: application/json' -d '{}' "$base_url/api/tags/")"
status_201="$(curl -sS -o "$temp_dir/201.json" -w '%{http_code}' -u "$auth" \
  -H 'Content-Type: application/json' -d '{"name":"sd6-evidence-temporary"}' "$base_url/api/tags/")"
tag_id="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["id"])' "$temp_dir/201.json")"
status_204="$(curl -sS -o "$temp_dir/204.txt" -w '%{http_code}' -u "$auth" \
  -X DELETE "$base_url/api/tags/$tag_id/")"
status_404="$(curl -sS -o "$temp_dir/404.json" -w '%{http_code}' -u "$auth" \
  "$base_url/api/tags/$tag_id/")"

printf 'GET /api/documents/ autenticado -> HTTP %s\n' "$status_200"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print({"count":d["count"],"results_type":type(d["results"]).__name__})' "$temp_dir/200.json"
printf 'POST /api/tags/ vazio -> HTTP %s\n' "$status_400"
python3 -c 'import json,sys; print(json.load(open(sys.argv[1])))' "$temp_dir/400.json"
printf 'POST /api/tags/ válido -> HTTP %s\n' "$status_201"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print({"id":d["id"],"name":d["name"]})' "$temp_dir/201.json"
printf 'DELETE /api/tags/%s/ -> HTTP %s; body_bytes=%s\n' \
  "$tag_id" "$status_204" "$(wc -c < "$temp_dir/204.txt")"
printf 'GET tag removida -> HTTP %s\n' "$status_404"
python3 -c 'import json,sys; print(json.load(open(sys.argv[1])))' "$temp_dir/404.json"
printf 'GET /api/documents/ sem autenticação -> HTTP %s\n' "$status_401"
python3 -c 'import json,sys; print(json.load(open(sys.argv[1])))' "$temp_dir/401.json"
