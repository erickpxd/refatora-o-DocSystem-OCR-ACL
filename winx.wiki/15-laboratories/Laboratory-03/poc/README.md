---
title: "PoC da ACL de OCR"
---

Esta prova de conceito instala um parser externo no Paperless-ngx v3.2.1 e o
conecta a um OCR Mock FastAPI. O Mock produz texto e PDF determinísticos; não
executa OCR real.

Os comandos desta página devem ser executados na raiz do
[repositório de código](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx).

## Componentes

- `acl/`: pacote Python `paperless-ocr-acl` e imagem derivada do Paperless;
- `ocr-mock/`: API FastAPI isolada de Django e PostgreSQL;
- `contract/openapi.yaml`: contrato HTTP `1.0`;
- `tests/`: testes unitários, de contrato e do registry;
- `scripts/`: preparação, execução, logs e testes reproduzíveis;
- `docker-compose.poc.yml`: overlay sobre o Compose do laboratório.

## Preparar e iniciar

Na raiz do repositório:

```bash
./poc/scripts/setup-poc.sh
./poc/scripts/start-poc.sh
```

O setup cria ou complementa o `.env`, gera um token aleatório e habilita a
feature flag apenas no arquivo local ignorado pelo Git. A PoC usa o projeto
Compose isolado `paperless_acl_poc` e não remove volumes anteriores.

Verifique os serviços:

```bash
docker compose \
  --project-name paperless_acl_poc \
  --env-file .env \
  -f docker/docker-compose.yml \
  -f poc/docker-compose.poc.yml \
  ps
```

Crie uma conta para acesso manual:

```bash
docker compose \
  --project-name paperless_acl_poc \
  --env-file .env \
  -f docker/docker-compose.yml \
  -f poc/docker-compose.poc.yml \
  exec webserver python manage.py createsuperuser
```

Acesse <http://localhost:8000>.

## Executar testes

Testes isolados:

```bash
./poc/scripts/test-poc.sh
```

Fluxo integrado iniciado pelo endpoint real do monolito:

```bash
./poc/scripts/test-integration.sh
```

O segundo script gera um PDF sintético único e valida upload, Celery, registry,
ACL, Mock, persistência e conteúdo recuperado pela API. Consulte os
[resultados registrados](../atividade-2/resultados-poc).

## Operação e rollback

```bash
# Logs
./poc/scripts/logs-poc.sh

# Encerrar sem apagar volumes
./poc/scripts/stop-poc.sh
```

Para impedir que o parser externo participe da seleção, defina
`OCR_ACL_ENABLED=false` no `.env` e recrie o `webserver`. O Tesseract original
continua instalado e volta a ser selecionado pelo registry.

Não use `down -v` no fluxo normal, pois isso remove banco, mídia e índice da
PoC.

## Variáveis principais

| Variável | Finalidade |
|---|---|
| `OCR_ACL_ENABLED` | habilita a participação do parser externo |
| `OCR_ACL_ENDPOINT` | endpoint interno `/v1/ocr` |
| `OCR_SERVICE_TOKEN` | segredo compartilhado entre ACL e Mock |
| `OCR_ACL_TIMEOUT_SECONDS` | timeout total da chamada |
| `OCR_ACL_CONNECT_TIMEOUT_SECONDS` | timeout de conexão |
| `OCR_ACL_MAX_RESPONSE_BYTES` | limite da resposta e do artefato |
| `OCR_MOCK_MAX_UPLOAD_BYTES` | limite do documento recebido pelo Mock |

Credenciais reais nunca devem ser adicionadas ao `.env.example`, Compose,
logs ou documentação.

