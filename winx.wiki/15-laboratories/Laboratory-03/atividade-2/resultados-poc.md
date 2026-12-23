---
title: "Resultados da PoC"
---

**Execução:** 18 de outubro de 2026  
**Paperless-ngx:** v3.2.1, commit `7575d6078227ebdb4cf443f263d53ebc7575aa37`  
**Escopo:** ACL e OCR Mock; nenhum OCR real

## Testes automatizados

Comando:

```bash
./poc/scripts/test-poc.sh
```

Resultado observado:

```text
16 passed, 1 warning
```

O aviso é uma depreciação do `TestClient` do FastAPI/Starlette e não representa
falha dos testes. Foram validados registro e seleção, compatibilidade com
`ParserProtocol`, contrato válido, MIME não suportado, autenticação, serviço
indisponível, timeout, resposta inválida, feature flag e preservação do parser
legado.

## Integração completa

Comando:

```bash
./poc/scripts/test-integration.sh
```

Resultado final observado:

```text
task_id=5b9fa0a5-30d8-4e28-b5b8-221a742b51e4
status=success
document_id=4
content_marker=OCR Mock deterministic result
flow=API upload -> Celery -> ConsumerPlugin -> ParserRegistry -> ACL -> OCR Mock -> persistência/indexação
```

Validações adicionais no banco e índice:

```text
{'id': 4, 'content_marker': True, 'archive': True, 'thumbnail': True, 'page_count': 1}
search_ids= [1, 3, 2, 4]
```

Os IDs correspondem exclusivamente às execuções sintéticas feitas durante a
validação; o documento final `4` aparece nos resultados da busca. O log
confirmou:

- carregamento do entry point `ocr_acl`;
- seleção de `AclDocumentParser` pelo registry;
- recebimento de `documents.tasks.consume_file` pelo worker;
- `POST /v1/ocr` respondido com HTTP 200;
- retorno da ACL com request id e warning do Mock;
- conclusão da tarefa Celery com `document_id=4`.

![Conteúdo retornado pelo OCR Mock](/assets/screenshots/laboratorio-3/03-document-ocr-mock.png)

*Figura — Documento `4` na aba Content, contendo o texto determinístico,
MIME type, idioma e checksum retornados pela PoC. Não representa OCR real.*

## Feature flag e rollback

Com a flag ativa, a consulta real ao registry retornou `AclDocumentParser`.
Com `OCR_ACL_ENABLED=false`, a mesma consulta retornou
`RasterisedDocumentParser`. Isso valida o mecanismo de rollback, mas não
substitui um ensaio operacional com falha induzida em produção.

## Estado dos serviços

Na conclusão do teste, `webserver`, `ocr-mock`, `db` e `broker` estavam em
estado `healthy`. A aplicação permaneceu disponível em
<http://localhost:8000>.

## Evidências visuais

O catálogo em [`screenshots/README.md`](../screenshots/README) informa
onde cada captura foi utilizada. As imagens usam somente documentos sintéticos
e não contêm senhas.

