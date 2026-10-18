#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="$PROJECT_ROOT/.env"
COMPOSE=(
  docker compose
  --project-name paperless_acl_poc
  --env-file "$ENV_FILE"
  -f "$PROJECT_ROOT/docker/docker-compose.yml"
  -f "$PROJECT_ROOT/poc/docker-compose.poc.yml"
)

[[ -f "$ENV_FILE" ]] || {
  echo "Erro: execute ./poc/scripts/setup-poc.sh primeiro." >&2
  exit 1
}

port="$(sed -n 's/^PAPERLESS_PORT=//p' "$ENV_FILE" | tail -1)"
port="${port:-8000}"
base_url="http://localhost:$port"
curl --fail --silent --show-error "$base_url/api/" >/dev/null

temp_dir="$(mktemp -d)"
trap 'rm -rf "$temp_dir"' EXIT
sample="$temp_dir/poc-acl-$RANDOM.pdf"
username="poc_integration"
password="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"

python3 - "$sample" <<'PY'
import sys
from pathlib import Path

target = Path(sys.argv[1])
label = f"Synthetic ACL integration document {target.name}".encode("ascii")
stream = b"BT /F1 12 Tf 72 720 Td (" + label + b") Tj ET"
objects = [
    b"<< /Type /Catalog /Pages 2 0 R >>",
    b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
    b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
]
pdf = bytearray(b"%PDF-1.4\n")
offsets = [0]
for number, body in enumerate(objects, 1):
    offsets.append(len(pdf))
    pdf.extend(f"{number} 0 obj\n".encode())
    pdf.extend(body + b"\nendobj\n")
xref = len(pdf)
pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
for offset in offsets[1:]:
    pdf.extend(f"{offset:010d} 00000 n \n".encode())
pdf.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
target.write_bytes(pdf)
PY

"${COMPOSE[@]}" exec -T \
  -e POC_USERNAME="$username" \
  -e POC_PASSWORD="$password" \
  webserver python manage.py shell -c '
import os
from django.contrib.auth import get_user_model
User = get_user_model()
user, _ = User.objects.get_or_create(username=os.environ["POC_USERNAME"])
user.is_staff = True
user.is_superuser = True
user.is_active = True
user.set_password(os.environ["POC_PASSWORD"])
user.save()
' >/dev/null

upload_response="$(
  curl --fail --silent --show-error \
    --user "$username:$password" \
    --form "document=@$sample;type=application/pdf" \
    "$base_url/api/documents/post_document/"
)"
task_id="$(
  python3 -c 'import json,sys; data=json.load(sys.stdin); print(data["task_id"] if isinstance(data, dict) else data)' \
    <<<"$upload_response"
)"

status="pending"
task_response=""
for _ in $(seq 1 30); do
  task_response="$(
    curl --fail --silent --show-error \
      --user "$username:$password" \
      "$base_url/api/tasks/?task_id=$task_id"
  )"
  status="$(
    python3 -c 'import json,sys; data=json.load(sys.stdin); print(data["results"][0]["status"] if data["results"] else "pending")' \
      <<<"$task_response"
  )"
  [[ "$status" == "success" || "$status" == "failure" ]] && break
  sleep 2
done

if [[ "$status" != "success" ]]; then
  echo "Falha: tarefa $task_id terminou com status $status." >&2
  python3 -c 'import json,sys; data=json.load(sys.stdin); print(json.dumps(data, indent=2))' \
    <<<"$task_response" >&2
  exit 1
fi

document_id="$(
  python3 -c 'import json,sys; data=json.load(sys.stdin); print(data["results"][0]["related_document_ids"][0])' \
    <<<"$task_response"
)"
document_response="$(
  curl --fail --silent --show-error \
    --user "$username:$password" \
    "$base_url/api/documents/$document_id/"
)"

python3 - "$task_id" "$document_id" "$document_response" <<'PY'
import json
import sys

document = json.loads(sys.argv[3])
expected = "OCR Mock deterministic result"
if not document.get("content", "").startswith(expected):
    raise SystemExit("Conteúdo persistido não veio do OCR Mock.")
print(f"task_id={sys.argv[1]}")
print("status=success")
print(f"document_id={sys.argv[2]}")
print(f"content_marker={expected}")
print("flow=API upload -> Celery -> ConsumerPlugin -> ParserRegistry -> ACL -> OCR Mock -> persistência/indexação")
PY

