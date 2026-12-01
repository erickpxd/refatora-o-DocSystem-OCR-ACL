---
title: "Arquitetura da PoC da ACL"
---

## Escopo implementado

A PoC adiciona componentes ao redor do Paperless-ngx v3.2.1 sem alterar seu
código-fonte:

1. `paperless-ocr-acl`, pacote instalado na imagem derivada;
2. `AclDocumentParser`, descoberto pelo entry point
   `paperless_ngx.parsers`;
3. `OcrAclClient`, responsável por tradução, autenticação, timeout e validação;
4. `ocr-mock`, serviço FastAPI determinístico;
5. overlay Docker Compose que conecta os componentes pela rede interna.

O [diagrama C4 Nível 2](../diagrams/c4-container-poc) apresenta os
contêineres, protocolos e limites.

## Fluxo implementado

```text
POST /api/documents/post_document/
  → consume_file no Celery/Valkey
  → ConsumerPlugin
  → ParserRegistry
  → AclDocumentParser
  → POST http://ocr-mock:8001/v1/ocr
  → validação e tradução da resposta
  → ConsumerPlugin
  → PostgreSQL, volumes e índice Tantivy
```

O parser externo tem score `30`; o Tesseract tem score `10`. A ACL só participa
quando a feature flag está ativa e o processamento remoto está permitido. Com a
flag desativada, o registry seleciona `RasterisedDocumentParser` sem precisar
alterar o core.

## Contrato e autenticação

O contrato `1.0` está formalizado em
[`poc/contract/openapi.yaml`](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/main/poc/contract/openapi.yaml). A requisição é
multipart, com o documento binário e um JSON de opções. O Mock exige:

- `Authorization: Bearer <token>`;
- `X-Contract-Version: 1.0`;
- `X-Request-ID` igual ao `request_id` do DTO.

O token é gerado no `.env` local e nunca é versionado. A ACL verifica código
HTTP, schema, tamanho, request id e SHA-256 do documento e do artefato retornado.

## Política de falha

Timeout, conexão recusada, autenticação negada, resposta inválida e divergência
de checksum são convertidos em `ParseError`. Não há retry ou fallback
automático após erro ambíguo. O operador pode corrigir a causa e reprocessar o
documento ou desativar a feature flag para usar o legado.

