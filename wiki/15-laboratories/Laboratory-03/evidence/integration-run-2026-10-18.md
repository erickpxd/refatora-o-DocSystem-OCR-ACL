---
title: "Evidência reproduzível — integração ACL/OCR Mock"
---

Esta evidência não contém token, senha, documento real nem texto sensível.

## Identificação

- Paperless-ngx v3.2.1;
- revisão da imagem: `7575d6078227ebdb4cf443f263d53ebc7575aa37`;
- tarefa: `5b9fa0a5-30d8-4e28-b5b8-221a742b51e4`;
- documento sintético persistido: `4`.

## Saída do teste

```text
status=success
content_marker=OCR Mock deterministic result
archive=True
thumbnail=True
page_count=1
search_contains_document_4=True
```

## Trechos sanitizados dos logs

```text
Loaded third-party parser 'Paperless OCR ACL PoC' ... entrypoint: 'ocr_acl'
Task documents.tasks.consume_file[5b9fa0a5-...] received
Document handled by third-party parser 'Paperless OCR ACL PoC'
OCR ACL processou request_id=eafef43a-... mime_type=application/pdf warnings=1
POST /v1/ocr HTTP/1.1 200 OK
Document ... consumption finished
Task documents.tasks.consume_file[5b9fa0a5-...] succeeded ... {'document_id': 4}
```

## Reprodução

```bash
./poc/scripts/setup-poc.sh
./poc/scripts/start-poc.sh
./poc/scripts/test-integration.sh
```

A execução cria um usuário técnico local com senha aleatória, gera um PDF
sintético único, envia-o pelo endpoint de upload, acompanha a tarefa e valida o
conteúdo recuperado pela API. Credenciais não são exibidas nem versionadas.

