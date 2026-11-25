# Teste de integração: upload → OCR → persistência → busca

Cenário único que prova, numa stack real e descartável, que um documento
enviado é processado pelo OCR, tem o conteúdo gravado e é encontrado pela
busca — no **legado** e no caminho **modernizado** (OCR Service + busca
roteada). Complementa `poc/scripts/test-integration.sh` (OCR com mock) e o
`make browser-e2e` (mesmo fluxo pelo navegador, só no modo modernizado).

```bash
make upload-search-e2e                          # os dois modos
E2E_MODES=legacy make upload-search-e2e         # um modo só
scripts/test-e2e-upload-search.sh /caminho/relatorio
```

Requer Docker + Compose e os repositórios `paperless-ocr-service` e
`paperless-search-service` ao lado deste (o overlay faz `build` deles). Não usa
o seu `.env` nem seus volumes: cada execução cria um projeto Compose próprio
com credenciais aleatórias e o remove no final (`down --volumes`), inclusive
em caso de falha. Código de saída `0` = tudo passou; `1` = alguma etapa falhou.

## O que cada modo executa

| Modo | `OCR_ACL_ENABLED` | `SEARCH_ACL_ENABLED` | OCR | Busca |
| --- | --- | --- | --- | --- |
| `legacy` | `false` | `false` | parser do próprio Paperless | índice Tantivy |
| `modernized` | `true` | `true` | `ocr-service` real | Search Service |

Nos dois, os fallbacks estão **desligados** (`OCR_ACL_FALLBACK_ENABLED`,
`SEARCH_ACL_FALLBACK_ENABLED`, `SEARCH_ACL_FALLBACK_ON_EMPTY`): o teste só passa
se o serviço de fato respondeu, nunca por degradação silenciosa ao legado.

## Etapas (rodam dentro do `webserver`, via `scripts/e2e_upload_search.py`)

1. **upload** de um PNG com um marcador único (`ZEE` + 8 letras sem ambiguidade
   para o OCR) em `/api/documents/post_document/`;
2. **celery_task_success**: aguarda a tarefa terminar em `SUCCESS` (até 150 s)
   e exige exatamente um documento relacionado;
3. **content_persisted_with_marker**: o `content` do documento gravado contém o
   marcador (tolerando espaços e caixa que o OCR altere);
4. busca:
   - `legacy` — **search_legacy_finds_document**: `?text=<marcador>` devolve o
     documento;
   - `modernized` — **search_routed_empty_before_projection**: antes de o
     documento existir no Search Service, a mesma consulta **não** o devolve
     (prova que quem responde é o serviço, não o Tantivy);
     **project_document_into_search_service** (o monólito ainda não indexa no
     serviço na ingestão — só o backfill, ver `search-routing.md`, limitação 7);
     **search_routed_finds_document**: agora a consulta o devolve.

Depois de cada modo, `verify-logs` confere nos logs do webserver o caminho
tomado: no modernizado, `acl.ocr.succeeded` com `ocr_source=ocr-service` **para
o `task_id` do upload**, ao menos um `search.routing.request_routed` e nenhum
fallback; no legado, **nenhum** evento de ACL de OCR nem de roteamento.

## Relatório (artefato)

Gravado em `reports/e2e-upload-search/` (ignorado pelo git): `summary.json`,
`junit.xml` (formato lido pelo GitLab), `mode-<modo>.json` (etapas, tempos,
marcador, evidência de log) e `webserver-<modo>.log`. Em CI com runner Docker,
publique a pasta com `artifacts: {paths: [reports/e2e-upload-search], reports:
{junit: reports/e2e-upload-search/junit.xml}, when: always}`.

### Execução de referência (2026-11-25, stack real, imagens 3.2.1)

| Modo | Resultado | Evidência de log |
| --- | --- | --- |
| `legacy` | PASS — upload 0,9 s, tarefa 4,6 s, conteúdo `ZEETRHHPFBX` == marcador, busca 0,2 s | 0 eventos de ACL de OCR / busca |
| `modernized` | PASS — tarefa 2,4 s, conteúdo `ZEEWRPMMZZP` == marcador, vazio antes da projeção, achado depois | 1 `acl.ocr.succeeded` (ocr-service) para a tarefa; 2 `request_routed`; 0 fallbacks |

## CI

A lógica de decisão (marcador, tolerância do conteúdo, `verify-logs`, relatório
e código de saída) tem testes unitários em
`poc/tests/test_e2e_upload_search.py`, que rodam no job `test` sem Docker —
inclusive os caminhos de reprovação. A execução contra a stack precisa de um
daemon Docker e dos repositórios irmãos, que o pipeline atual **não** tem
(o job `compose` só valida a sintaxe); por isso `make upload-search-e2e` não é
um job automático hoje.
