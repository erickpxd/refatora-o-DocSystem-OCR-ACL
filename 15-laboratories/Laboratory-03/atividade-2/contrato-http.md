---
title: "Contrato HTTP ACL ↔ OCR Mock"
---

A especificação normativa está em
[`poc/contract/openapi.yaml`](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/main/poc/contract/openapi.yaml). Este documento
resume as decisões operacionais do contrato `1.0`.

## Endpoint

```text
POST /v1/ocr
Content-Type: multipart/form-data
Authorization: Bearer <service-token>
X-Contract-Version: 1.0
X-Request-ID: <uuid/correlation-id>
```

A requisição contém duas partes:

- `file`: bytes do documento com seu MIME type;
- `options`: JSON com `schema_version`, `request_id`, `filename`, `mime_type`,
  `language` e `produce_archive`.

O DTO não contém objetos Django, IDs do banco, paths internos do contêiner ou
credenciais do usuário final.

## Resposta de sucesso

```json
{
  "schema_version": "1.0",
  "request_id": "correlation-id",
  "status": "succeeded",
  "text": "texto simulado",
  "page_count": 1,
  "input_sha256": "sha256-do-documento",
  "archive": {
    "mime_type": "application/pdf",
    "sha256": "sha256-do-pdf",
    "content_base64": "..."
  },
  "warnings": ["mock_result_not_real_ocr"]
}
```

`archive` pode ser `null` quando não solicitado. A ACL aceita sucesso somente
com HTTP 200, `Content-Type: application/json`, schema válido, request id
correspondente e checksums corretos.

## Erros

Erros do serviço usam `application/problem+json`:

| HTTP | Código principal | Retry automático |
|---|---|---|
| 400 | contrato, request id ou MIME divergente | não |
| 401 | token ausente/incorreto | não |
| 413 | documento acima do limite | não |
| 415 | MIME não suportado | não |
| 422 | JSON de opções inválido | não |
| 503 | serviço sem configuração | não |

Timeout, conexão recusada e HTTP 5xx são categorizados pela ACL como
indisponibilidade. A PoC não faz retry nem fallback automático, pois a ausência
de resposta não prova que o serviço deixou de processar a requisição.

## Limites padrão

| Limite | Valor | Configuração |
|---|---:|---|
| upload para o Mock | 10 MiB | `OCR_MOCK_MAX_UPLOAD_BYTES` |
| resposta/artefato aceito pela ACL | 8 MiB | `OCR_ACL_MAX_RESPONSE_BYTES` |
| conexão | 2 s | `OCR_ACL_CONNECT_TIMEOUT_SECONDS` |
| chamada | 10 s | `OCR_ACL_TIMEOUT_SECONDS` |

Os limites são adequados apenas ao corpus sintético da PoC e devem ser medidos
com documentos representativos antes da implementação do OCR real.

