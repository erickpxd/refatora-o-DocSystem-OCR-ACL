#!/usr/bin/env bash
# =============================================================================
# Benchmark e Coleta de Baseline do Pipeline de OCR no Paperless-ngx
# =============================================================================
# Executa upload de 3 documentos representativos:
#   1. Imagem PNG (cartão de visita / texto renderizado)
#   2. PDF Nativo (gerado com texto vetorial e fontes)
#   3. PDF Escaneado (imagem embutida em página PDF, exigindo OCR real)
#
# Mede o tempo total de processamento (Celery -> ACL/OCR -> Persistência)
# e verifica a integridade do texto extraído.
# =============================================================================

set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$PROJECT_ROOT/scripts/lib/common.sh"

require_docker
require_env

COMPOSE_MODERNIZED=(
  docker compose
  --project-name paperless_capstone
  --env-file "$ENV_FILE"
  -f "$PROJECT_ROOT/docker/docker-compose.yml"
  -f "$PROJECT_ROOT/docker/docker-compose.modernized.yml"
)

info "Iniciando benchmark de baseline..."

port="$(config_value PAPERLESS_PORT 8000)"
base_url="http://localhost:$port"

# Garante que a API do Paperless responda
attempt=0
while ! curl --fail --silent --location "$base_url/api/" >/dev/null 2>&1; do
  attempt=$((attempt + 1))
  if [[ $attempt -ge 15 ]]; then
    fail "Paperless-ngx não está respondendo em $base_url/api/. Execute 'make modernized-up' primeiro."
    exit 1
  fi
  sleep 2
done

temp_dir="$(mktemp -d)"
trap 'rm -rf "$temp_dir"' EXIT

username="benchmark_runner"
password="$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"

info "Criando usuário de serviço temporário para o teste..."
docker compose --env-file "$ENV_FILE" -f "$PROJECT_ROOT/docker/docker-compose.yml" exec -T \
  -e BENCH_USER="$username" \
  -e BENCH_PASS="$password" \
  webserver python manage.py shell -c '
import os
from django.contrib.auth import get_user_model
User = get_user_model()
user, _ = User.objects.get_or_create(username=os.environ["BENCH_USER"])
user.is_staff = True
user.is_superuser = True
user.is_active = True
user.set_password(os.environ["BENCH_PASS"])
user.save()
' >/dev/null

# -----------------------------------------------------------------------------
# Geração dos Documentos de Teste
# -----------------------------------------------------------------------------
png_sample="$temp_dir/sample_image.png"
pdf_native="$temp_dir/sample_native.pdf"
pdf_scanned="$temp_dir/sample_scanned.pdf"

info "Gerando os 3 arquivos de amostra..."

# 1. Imagem PNG usando Python Pillow
python3 - "$png_sample" <<'PY'
import sys
from PIL import Image, ImageDraw, ImageFont

target = sys.argv[1]
img = Image.new("RGB", (600, 200), color=(255, 255, 255))
draw = ImageDraw.Draw(img)
text = "JALA UNIVERSITY CAPSTONE 2026\nOCR BENCHMARK SAMPLE PNG TEXT"
draw.text((20, 50), text, fill=(0, 0, 0))
img.save(target)
PY

# 2. PDF Nativo
python3 - "$pdf_native" <<'PY'
import sys
from pathlib import Path

target = Path(sys.argv[1])
stream = b"BT /F1 14 Tf 50 720 Td (JALA UNIVERSITY CAPSTONE NATIVE PDF CONTENT 2026) Tj ET"
objects = [
    b"<< /Type /Catalog /Pages 2 0 R >>",
    b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
    b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
]
pdf = bytearray(b"%PDF-1.4\n")
offsets = [0]
for idx, body in enumerate(objects, 1):
    offsets.append(len(pdf))
    pdf.extend(f"{idx} 0 obj\n".encode())
    pdf.extend(body + b"\nendobj\n")
xref = len(pdf)
pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
for off in offsets[1:]:
    pdf.extend(f"{off:010d} 00000 n \n".encode())
pdf.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
target.write_bytes(pdf)
PY

# 3. PDF Escaneado (imagem embutida)
python3 - "$pdf_scanned" "$png_sample" <<'PY'
import sys
from PIL import Image
from pathlib import Path

target = Path(sys.argv[1])
source_png = sys.argv[2]
img = Image.open(source_png).convert("RGB")
img.save(target, "PDF", resolution=100.0)
PY

# -----------------------------------------------------------------------------
# Função de Execução de Benchmark
# -----------------------------------------------------------------------------
run_test() {
  local doc_name="$1"
  local file_path="$2"
  local mime_type="$3"
  local expected_text="$4"

  info "Submetendo [$doc_name] ($mime_type)..."
  local start_time
  start_time=$(date +%s%3N)

  local upload_resp
  upload_resp="$(
    curl --fail --silent --show-error \
      --user "$username:$password" \
      --form "document=@$file_path;type=$mime_type" \
      "$base_url/api/documents/post_document/"
  )"

  local task_id
  task_id="$(python3 -c 'import json,sys; data=json.load(sys.stdin); print(data["task_id"] if isinstance(data, dict) else data)' <<<"$upload_resp")"

  # Polling do status da tarefa Celery
  local status="pending"
  local task_resp=""
  for _ in $(seq 1 45); do
    task_resp="$(
      curl --fail --silent --show-error \
        --user "$username:$password" \
        "$base_url/api/tasks/?task_id=$task_id"
    )"
    status="$(python3 -c 'import json,sys; data=json.load(sys.stdin); print(data["results"][0]["status"] if data["results"] else "pending")' <<<"$task_resp")"
    [[ "$status" == "success" || "$status" == "failure" ]] && break
    sleep 2
  done

  local end_time
  end_time=$(date +%s%3N)
  local latency_ms=$((end_time - start_time))

  if [[ "$status" != "success" ]]; then
    fail "[$doc_name] Falhou com status: $status em ${latency_ms}ms"
    return 1
  fi

  local doc_id
  doc_id="$(python3 -c 'import json,sys; data=json.load(sys.stdin); print(data["results"][0]["related_document_ids"][0])' <<<"$task_resp")"

  local doc_resp
  doc_resp="$(
    curl --fail --silent --show-error \
      --user "$username:$password" \
      "$base_url/api/documents/$doc_id/"
  )"

  local match_status
  match_status="$(
    python3 - "$doc_resp" "$expected_text" <<'PY'
import json, sys
doc = json.loads(sys.argv[1])
expected = sys.argv[2].lower()
content = doc.get("content", "").lower()
if expected in content:
    print("MATCH")
else:
    print(f"MISMATCH (Tamanho do texto extraído: {len(content)})")
PY
  )"

  ok "[$doc_name] Sucesso! Tempo total: ${latency_ms}ms | Validação de Conteúdo: $match_status"
}

# -----------------------------------------------------------------------------
# Execução
# -----------------------------------------------------------------------------
echo "==================================================================="
echo "RESULTADOS DE BASELINE E BENCHMARK"
echo "==================================================================="
run_test "1. Imagem PNG" "$png_sample" "image/png" "CAPSTONE"
run_test "2. PDF Nativo" "$pdf_native" "application/pdf" "NATIVE PDF CONTENT"
run_test "3. PDF Escaneado" "$pdf_scanned" "application/pdf" "CAPSTONE"
echo "==================================================================="
ok "Benchmark de baseline finalizado com sucesso."
