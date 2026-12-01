---
title: "Evidência da auditoria do contrato — 18/10/2026"
---

## Escopo

Revisão de `poc/contract/openapi.yaml` contra:

- `poc/acl/src/paperless_ocr_acl/contracts.py`;
- `poc/acl/src/paperless_ocr_acl/client.py`;
- `poc/acl/src/paperless_ocr_acl/parser.py`;
- `poc/ocr-mock/src/ocr_mock/main.py`.

## Validações executadas

```text
markdown_links=ok
openapi_yaml=ok
16 passed, 1 warning
```

O warning é a mesma depreciação de `TestClient` registrada na Atividade 2.
`docker compose config --quiet` também terminou com código zero.

Os serviços `webserver`, `ocr-mock`, `db` e `broker` permaneceram `healthy`.

## Exceção contratual confirmada

Foi enviado ao Mock um `POST /v1/ocr` autenticado, mas sem as partes
multipart obrigatórias, a partir da rede interna do Compose. Resultado:

```text
framework_validation_status=422
content_type=application/json
```

Isso confirma que erros de binding produzidos pelo FastAPI antes de executar o
handler não usam o `ErrorEnvelope` em `application/problem+json`. Nenhum
documento foi processado nesse teste. A divergência foi registrada como
pendência da Fase 2; o OpenAPI e o código da PoC não foram alterados.

