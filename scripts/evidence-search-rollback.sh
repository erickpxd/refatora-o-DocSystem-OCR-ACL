#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE=(
  docker compose
  --env-file "$PROJECT_ROOT/.env"
  -f "$PROJECT_ROOT/docker/docker-compose.yml"
  -f "$PROJECT_ROOT/docker/docker-compose.modernized.yml"
)

echo '$ POST projeção sintética; DELETE; repetir DELETE'
"${COMPOSE[@]}" exec -T search-service python -c "
import http.client
import json
import os

connection = http.client.HTTPConnection('localhost', 8002)
headers = {
    'Authorization': 'Bearer ' + os.environ['SEARCH_SERVICE_TOKEN'],
    'Content-Type': 'application/json',
}
payload = json.dumps({
    'document_id': 'sd6-rollback-evidence',
    'title': 'Rollback evidence',
    'content': 'synthetic test projection',
    'tags': ['evidence'],
})
connection.request('POST', '/api/v1/search/index', payload, headers)
response = connection.getresponse()
print(f'index_status={response.status}')
response.read()

path = '/api/v1/search/index/sd6-rollback-evidence'
connection.request('DELETE', path, headers=headers)
response = connection.getresponse()
body = response.read()
print(f'rollback_status={response.status} body_bytes={len(body)}')

connection.request('DELETE', path, headers=headers)
response = connection.getresponse()
body = response.read().decode()
print(f'repeated_rollback_status={response.status} body={body}')
"
