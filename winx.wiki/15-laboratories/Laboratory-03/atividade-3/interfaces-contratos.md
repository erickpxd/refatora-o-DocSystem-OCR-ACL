---
title: "Interfaces e contratos da migração de OCR"
---

**Versão-alvo:** Paperless-ngx v3.2.1, commit
`7575d6078227ebdb4cf443f263d53ebc7575aa37`  
**Contrato HTTP revisado:** `1.0`  
**Data da revisão:** 18 de outubro de 2026

## 1. Escopo e classificação

Este documento descreve as fronteiras usadas pela PoC e as extensões necessárias
para a migração. Para evitar confundir evidência com intenção, cada item usa uma
das classificações abaixo:

- **Observado:** comportamento do código oficial analisado na Atividade 1;
- **Implementado:** comportamento executado e validado na PoC da Atividade 2;
- **Planejado:** proposta da Atividade 3, ainda não implementada.

A especificação normativa da interface HTTP implementada é
[`poc/contract/openapi.yaml`](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/main/poc/contract/openapi.yaml). Esta revisão não
alterou o contrato: o caminho de sucesso e os erros produzidos pelo handler
coincidem com a ACL e o OCR Mock. A seção 4.8 registra uma divergência residual
do framework que deve ser resolvida antes da Fase 2.

## 2. Mapa das interfaces

| Interface | Estado | Produtor | Consumidor | Forma |
|---|---|---|---|---|
| Upload para consumo | Observado | Web/API, pasta ou e-mail | tarefa `consume_file` | Celery/Valkey e arquivo temporário |
| Seleção do parser | Observado e Implementado | `ConsumerPlugin` | `ParserRegistry` | chamada Python por MIME, score e `allow_remote` |
| Paperless para parser externo | Implementado | `ConsumerPlugin` | `AclDocumentParser` | `ParserProtocol` |
| ACL para serviço OCR | Implementado | `OcrAclClient` | OCR Mock | HTTP multipart `/v1/ocr` |
| Parser para Paperless | Implementado | `AclDocumentParser` | `ConsumerPlugin` | getters do `ParserProtocol` |
| Persistência e indexação | Observado e validado na PoC | `ConsumerPlugin` e sinais | PostgreSQL, mídia e Tantivy | ORM, filesystem e chamadas internas |
| Idempotência persistida | Planejado | ACL | serviço OCR real | chave idempotente e armazenamento de resultado |
| Shadow/canário | Planejado | política de roteamento | legado e serviço OCR real | feature flag/workflow e métricas |

## 3. Paperless-ngx → parser externo

### 3.1 Contrato observado

O `ConsumerPlugin` detecta o MIME type, consulta o `ParserRegistry`, instancia o
parser selecionado, chama `configure(context)` e depois:

```python
parser.parse(document_path, mime_type, produce_archive=produce_archive)
```

O resultado é recuperado por `get_text()`, `get_date()`,
`get_archive_path()`, `get_thumbnail()`, `get_page_count()` e
`extract_metadata()`. O parser também deve operar como context manager para
liberar seus temporários. Esse contrato é estrutural: a classe da PoC satisfaz
o `ParserProtocol` real sem modificar o núcleo do Paperless-ngx.

### 3.2 Roteamento implementado

- entry point: `paperless_ngx.parsers` com nome `ocr_acl`;
- score da ACL: `30` quando `OCR_ACL_ENABLED=true` e o MIME é suportado;
- score do parser Tesseract observado na versão analisada: `10`;
- `uses_remote_service=True`, portanto `allow_remote=False` exclui a ACL;
- `OCR_ACL_ENABLED=false` faz `score()` retornar `None` e preserva a seleção do
  parser legado.

Na PoC, o Compose define `PAPERLESS_REMOTE_OCR_MODE=always`. Em migração
progressiva, o modo e workflows deverão selecionar apenas as coortes
autorizadas.

### 3.3 Dados de entrada e saída

| Direção | Dado | Obrigatório | Observação |
|---|---|---:|---|
| entrada | `document_path: Path` | sim | válido apenas durante o processamento no worker |
| entrada | `mime_type: str` | sim | deve estar na lista suportada |
| entrada | `produce_archive: bool` | sim | controla a solicitação do PDF de arquivo |
| entrada | contexto do parser | sim no fluxo real | configurado antes de `parse()` |
| saída | texto | sim | pode ser vazio pelo protocolo, mas deve ser monitorado |
| saída | data | não | a PoC retorna `None` |
| saída | archive PDF | não | presente quando solicitado e retornado pelo serviço |
| saída | thumbnail | sim no consumo normal | gerada localmente pela função do Paperless |
| saída | número de páginas | não | a PoC retorna `1` |
| saída | metadados | não | a PoC adiciona SHA-256 e MIME de entrada |

## 4. Parser/ACL → OCR Mock

### 4.1 Endpoints

| Método e caminho | Autenticação | Finalidade | Estado |
|---|---|---|---|
| `GET /health` | não | disponibilidade e versão do contrato | Implementado |
| `POST /v1/ocr` | Bearer | processar um documento | Implementado |

`GET /health` retorna JSON com `status: "ok"` e
`contract_version: "1.0"`. Ele não comprova qualidade do OCR nem prontidão de
dependências futuras; para produção, o serviço deverá separar liveness e
readiness.

### 4.2 Requisição implementada

```http
POST /v1/ocr
Authorization: Bearer <token-de-serviço>
X-Contract-Version: 1.0
X-Request-ID: <request-id>
Content-Type: multipart/form-data
Accept: application/json, application/problem+json
```

Partes multipart:

- `file`: documento binário, com nome e `Content-Type`;
- `options`: string JSON enviada como campo de formulário.

Todos os campos de `options` são obrigatórios no contrato HTTP:

| Campo | Tipo/restrição | Origem |
|---|---|---|
| `schema_version` | literal `1.0` | ACL |
| `request_id` | texto de 1 a 128 caracteres | UUID gerado pela ACL |
| `filename` | texto de 1 a 255 caracteres | nome do temporário recebido |
| `mime_type` | um dos MIME types aceitos | detecção feita pelo Paperless |
| `language` | texto de 2 a 64 caracteres | `PAPERLESS_OCR_LANGUAGE`, padrão `eng` |
| `produce_archive` | booleano | decisão do `ConsumerPlugin` |

O DTO proíbe campos extras. Os valores padrão existentes no DTO cliente são
conveniências internas; após serialização, os seis campos aparecem na
requisição.

### 4.3 MIME types aceitos

- `application/pdf`;
- `image/png`;
- `image/jpeg`;
- `image/tiff`.

O Mock compara o MIME declarado em `options` com o `Content-Type` da parte
`file` e rejeita divergências. A PoC não inspeciona magic bytes no serviço; a
detecção inicial permanece responsabilidade do Paperless-ngx.

### 4.4 Resposta de sucesso

HTTP `200`, `Content-Type: application/json`:

```json
{
  "schema_version": "1.0",
  "request_id": "correlation-id",
  "status": "succeeded",
  "text": "OCR Mock deterministic result\n...",
  "page_count": 1,
  "input_sha256": "64-caracteres-hexadecimais",
  "archive": {
    "mime_type": "application/pdf",
    "sha256": "64-caracteres-hexadecimais",
    "content_base64": "JVBERi0xLjQ..."
  },
  "warnings": ["mock_result_not_real_ocr"]
}
```

Todos os campos do envelope são obrigatórios. `page_count` e `archive` aceitam
`null`; cada item de `warnings` é texto e a lista aceita até 50 itens. O Mock
retorna `archive: null` quando `produce_archive=false`.

### 4.5 Erros implementados

O serviço responde com `application/problem+json` e o envelope:

```json
{
  "schema_version": "1.0",
  "request_id": "correlation-id-ou-unknown",
  "error": {
    "code": "unsupported_mime_type",
    "message": "MIME type não suportado pelo OCR Mock.",
    "retryable": false
  }
}
```

| HTTP | Código produzido pelo Mock | Condição |
|---:|---|---|
| 400 | `unsupported_contract_version` | header não é `1.0` |
| 400 | `request_id_mismatch` | header e DTO divergem |
| 400 | `mime_type_mismatch` | parte e DTO divergem |
| 400 | `empty_document` | arquivo vazio |
| 401 | `unauthorized` | token ausente ou incorreto |
| 413 | `payload_too_large` | upload acima do limite |
| 415 | `unsupported_mime_type` | tipo fora da lista |
| 422 | `invalid_options` | JSON ou schema inválido |
| 503 | `service_misconfigured` | token não configurado no Mock |

A ACL atual converte `401/403` em erro de autenticação, `5xx` e falhas de
conexão em indisponibilidade, timeout em erro de timeout e os demais status não
`200` em erro de resposta. O detalhe `retryable` não aciona retry automático na
PoC.

### 4.6 Limites, timeout e integridade

| Controle implementado | Padrão | Configuração |
|---|---:|---|
| upload lido pelo Mock | 10 MiB | `OCR_MOCK_MAX_UPLOAD_BYTES` |
| resposta/artefato aceito pela ACL | 8 MiB | `OCR_ACL_MAX_RESPONSE_BYTES` |
| conexão | 2 s | `OCR_ACL_CONNECT_TIMEOUT_SECONDS` |
| chamada HTTP | 10 s | `OCR_ACL_TIMEOUT_SECONDS` |

A ACL calcula SHA-256 do arquivo antes da chamada e exige o mesmo
`input_sha256` na resposta. O archive é decodificado com Base64 estrito, tem o
tamanho verificado e só é gravado se seu SHA-256 coincidir. Redirecionamentos
HTTP estão desabilitados.

Os limites foram exercitados apenas com documentos sintéticos pequenos. São
parâmetros da PoC, não SLOs de produção.

### 4.7 Idempotência, retries e falhas ambíguas

**Implementado:** o `request_id` fornece correlação, mas não idempotência. O
Mock não persiste a chave nem devolve um resultado anterior. A ACL não faz
retry nem fallback automático após timeout ou perda de conexão, porque o
serviço pode ter concluído o trabalho mesmo sem entregar a resposta.

**Planejado:** antes de ativar retries no OCR real, introduzir uma chave de
idempotência estável, armazenamento com retenção definida e semântica de replay.
Enquanto isso não existir, falhas ambíguas devem terminar de forma visível e ser
reprocessadas sob decisão operacional.

### 4.8 Resultado da auditoria OpenAPI × código

| Item | OpenAPI | Implementação revisada | Resultado |
|---|---|---|---|
| health | `GET /health` | `health()` | compatível |
| processamento | `POST /v1/ocr` | `process_document()` | compatível |
| autenticação/headers | Bearer, versão e request id | verificação no handler e envio no cliente | compatível |
| multipart | `file` + `options` JSON textual | `UploadFile`, `Form` e cliente `httpx` | compatível |
| sucesso | `OcrResult`, JSON 200 | schema Pydantic equivalente | compatível |
| MIME types | PDF, PNG, JPEG e TIFF | mesma lista no parser e no Mock | compatível |
| integridade | SHA-256 de entrada e archive | cálculo/verificação no cliente e Mock | compatível |
| erros tratados | `application/problem+json` | `_problem()` | compatível |
| erro de binding do framework | 422 descrito como `ErrorEnvelope` | FastAPI pode responder seu JSON padrão antes do handler | divergência conhecida |

A divergência ocorre, por exemplo, quando `file` ou `options` está ausente: a
validação de parâmetros do FastAPI acontece antes de `_problem()`. Também pode
haver resposta genérica em erro interno não tratado. A PoC continuará congelada
como evidência da Atividade 2; antes do OCR real, deve-se escolher entre instalar
handlers globais que normalizem esses erros ou documentar schemas adicionais no
OpenAPI, acompanhados de testes de contrato. Limites de upload e resposta são
configurações operacionais descritas no OpenAPI, não limites estruturais
codificados pelo schema.

A checagem executada no ambiente Compose confirmou `422 application/json` para
uma requisição autenticada sem as partes obrigatórias. O registro reproduzível
está em
[`evidence/contract-audit-2026-10-18.md`](../evidence/contract-audit-2026-10-18).

## 5. Retorno ao `ConsumerPlugin`

Após validar a resposta, o parser:

1. mantém o texto e a contagem de páginas em memória;
2. materializa o archive em seu diretório temporário, quando solicitado;
3. gera a thumbnail localmente com a função do Paperless;
4. expõe metadados técnicos sem passar modelos Django ao serviço;
5. remove o diretório temporário ao sair do context manager.

Falhas de configuração, transporte, contrato ou integridade são traduzidas em
`ParseError`. Não há estado parcial retornado ao `ConsumerPlugin`.

## 6. Persistência e indexação

Esta fronteira não foi movida para o microsserviço:

- o `ConsumerPlugin` cria o `Document` e grava `content` no PostgreSQL;
- original, archive e thumbnail são gravados nos volumes de mídia;
- o sinal de conclusão aciona os handlers existentes;
- o backend Tantivy indexa o conteúdo e os metadados autorizados.

Na execução integrada da PoC, a tarefa
`5b9fa0a5-30d8-4e28-b5b8-221a742b51e4` terminou com sucesso, criou o documento
`4`, persistiu o marcador `OCR Mock deterministic result`, archive, thumbnail e
uma página, e o ID `4` apareceu na consulta ao índice. Esses IDs pertencem ao
ambiente sintético registrado em
[`evidence/integration-run-2026-10-18.md`](../evidence/integration-run-2026-10-18).

## 7. Autenticação e comunicação interna

**Implementado na PoC:** segredo Bearer compartilhado em `.env`, comparado de
forma constante pelo Mock, e tráfego HTTP na rede interna do Compose. O segredo
não aparece no Compose versionado nem nos logs.

**Planejado para ambiente não local:** TLS obrigatório, identidade de workload
por mTLS ou token de curta duração, secret manager, rotação, escopo mínimo,
política de rede e auditoria. O token estático da PoC não deve ser promovido a
produção sem essa revisão.

## 8. Estados de processamento

| Estado | Origem | Significado | Próxima ação |
|---|---|---|---|
| `pending` | Celery/Paperless | tarefa aguardando worker | observar fila |
| `started` | Celery/Paperless | consumo em execução | acompanhar duração |
| `succeeded` | contrato HTTP | resposta OCR validável | traduzir ao parser |
| `success` | tarefa Paperless | persistência concluída | confirmar indexação |
| `failure` | tarefa Paperless | consumo terminou com erro | diagnosticar e reprocessar |

O contrato HTTP `1.0` não possui job assíncrono (`accepted`, `running` ou
`cancelled`). Se OCR real exigir processamento assíncrono, isso deverá ser uma
evolução versionada, não uma interpretação silenciosa do contrato atual.

## 9. Rollback da interface

Desabilitar `OCR_ACL_ENABLED` e recriar o `webserver` impede novas seleções da
ACL e devolve o tráfego futuro ao Tesseract. Essa operação não corrige
documentos já persistidos. Recuperação exige identificar a coorte afetada,
preservar evidências, restaurar ou reprocessar pelo legado e confirmar
novamente arquivo, conteúdo, metadados e índice. Os procedimentos estão em
[`plano-validacao-rollback.md`](plano-validacao-rollback).

