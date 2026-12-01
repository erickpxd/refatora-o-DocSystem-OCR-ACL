---
title: laboratorio-7
---

# Laboratório 7 — testes de integração e migração de dados

> Este relatório registra o estado durante a atividade. Consulte a [arquitetura atual](/03-architecture/Architecture-Overview) para a visão consolidada.

Diagnóstico e execução realizados em 15/11/2026 sobre os cinco repositórios do
workspace. Nenhuma migração destrutiva foi executada. A stack usada nos ensaios
possui volumes Docker próprios e dados sintéticos.

## Objetivos

### Atividade 1 — Teste de integração (em grupo)

- projetar testes entre os componentes principais do sistema moderno;
- validar Frontend ↔ Backend com HTTP 200, 201, 204, 400, 401, 404 e 500;
- validar schemas, tipos e campos obrigatórios dos payloads;
- validar chamadas Backend Moderno ↔ ACL, mapeamento moderno/legado e falhas.

### Atividade 2 — Migração de dados, risco e rollback (em grupo)

- escolher e justificar uma estratégia principal de migração;
- implementar backfill idempotente e checagens de consistência;
- definir riscos, janela, runbook, critérios de interrupção e reversão segura;
- registrar resultados reproduzíveis sem executar migração autoritativa.

O [catálogo de evidências](laboratorio-7-evidencias) liga cada requisito ao PNG,
comando, log bruto, resultado e limitação correspondentes.

## Diagnóstico do estado atual

| Componente | Estado atual | Evidências encontradas | Lacunas | Ação necessária |
|---|---|---|---|---|
| Frontend | Implementado | SPA Angular do Paperless-ngx v3.2.1, servida pelo monólito; login e `/api/documents/` validados na stack | Não existe SPA modernizada nem chamada direta aos novos serviços | Manter Paperless como fachada até Search preservar IAM e contratos da UI |
| Backend moderno | Parcialmente implementado | OCR e Search são FastAPI independentes, com OpenAPI, Dockerfiles e Bearer token | Não existe API Gateway; Search não é consumido pela SPA | Integrar por ACL/gateway sem expor serviços internos ao navegador |
| OCR Service | Implementado | `POST /api/v1/ocr/process`, Pydantic, Tesseract 5.3.0, PDF/imagens, checksums, Docker e healthcheck | Idempotência persistida e benchmark representativo pendentes | Executar shadow/canário somente após baseline e guardrails |
| Search Service | Parcialmente implementado | API FastAPI, SQLite próprio, upsert por `document_id`, consulta e remoção de projeção | Sem dual-write, consumidor de eventos, IAM por usuário ou roteamento da UI | Backfill e reconciliação antes de qualquer leitura autoritativa |
| ACL | Implementado | Entry point `paperless_ngx.parsers`, HTTP, tradução para `ParserProtocol`, schema/checksum, retry, timeout e fallback | Token estático; sem consulta idempotente após timeout ambíguo | Manter fallback e adicionar idempotência antes de ampliar tráfego |
| Integração com legado | Parcialmente implementado | UI/API → Celery/Valkey → registry → ACL → OCR → PostgreSQL/mídia/índice legado | Search moderno ainda isolado | Sincronizar Search sem ler tabelas internas do monólito |
| Testes automatizados | Implementado | Pytest/TestClient, contratos ACL, testes Docker dos serviços e healthcheck Compose | CI/CD não foi encontrado | Publicar pipeline com os comandos deste relatório |
| Migração de dados | Parcialmente implementado | Strangler/fallback de OCR; novo backfill idempotente e manifesto de rollback | Dual-write e reconciliação contínua ausentes | Pilotar com coorte sintética, contagens, amostras e permissões |
| Docker Compose | Implementado | PostgreSQL 18, Valkey 9, Paperless, ACL, OCR e Search; rede interna e `searchdata` | Search não tem porta pública intencionalmente | Aguardar readiness; nunca usar `down -v` no fluxo normal |
| Documentação | Parcialmente implementado | C4, ADRs, contratos e rollback na Wiki | Páginas antigas ainda descrevem OCR real como futuro e eventos de Search como existentes | Este relatório prevalece para o estado executado |

## Contexto Git após o fetch

`git fetch --all --prune` foi executado nos cinco repositórios. OCR e Search
permaneceram alinhados a `origin/develop`; a Wiki recebeu fast-forward seguro
para `b8929d7`, sem diferença de árvore e sem perder mudanças locais. A branch
remota histórica `origin/Lab6-atividade-1` (nome anterior incorreto) contém uma PoC Search paralela
Elasticsearch/PostgreSQL e um PDF. Ela não foi integrada porque duplicaria o
Search Service SQLite independente e misturaria arquiteturas incompatíveis.

![Branches e estados dos repositórios](/assets/evidence/laboratorio-7/11-git-repositorios.png)

O detalhamento por repositório está em [EV-11](laboratorio-7-evidencias#ev-11--git-e-organização).

## Arquitetura e fontes de verdade

- PostgreSQL e volumes `media`/`data` do Paperless são autoritativos para
  documentos, texto OCR, metadados, usuários, grupos e permissões.
- Valkey é broker do Celery, não banco autoritativo.
- O índice legado e `search.db` são projeções deriváveis. O ID do Paperless é
  preservado como `document_id` no Search.
- O OCR Service não possui banco: devolve texto/artefato à ACL, que os entrega
  ao pipeline do monólito. Não existe base OCR independente a migrar agora.
- A ACL é adaptador dentro do Paperless. A chamada HTTP síncrona ao OCR ocorre
  dentro da tarefa assíncrona do Celery.

Autenticação da UI/API permanece no Django (sessão, Basic ou Token no ambiente
testado). OCR e Search usam Bearer token entre serviços. Search não pode ser
exposto à SPA enquanto não aplicar permissões por objeto do Paperless.

![Stack modernizada saudável](/assets/evidence/laboratorio-7/01-ambiente-docker.png)

*EV-01 — Paperless, PostgreSQL, Valkey, OCR e Search saudáveis; UI, API e Celery verificados.*

## Contratos e códigos HTTP

No Paperless real foram exercitados `200`, `201`, `204` sem corpo, `400`, `401`
e `404` com `GET /api/documents/` e CRUD temporário de tag. O usuário e a tag
técnicos foram removidos. `500` não foi induzido no monólito: provocar falha
interna em persistência não acrescentaria segurança ao contrato.

No OCR, `200`, `400`, `401`, `404` e `500` têm validação Pydantic de
`OcrResult`/`ErrorEnvelope`; o `500` usa falha controlada do motor. `201` e
`204` não pertencem ao processamento OCR. No Search, `200`, `204`, `401`,
`404` e `422` são cobertos. `201` não foi forçado porque indexação é upsert e
pode criar ou substituir uma projeção.

![Respostas HTTP reais](/assets/evidence/laboratorio-7/05-respostas-http-reais.png)

*EV-05 — códigos 200, 201, 204 sem corpo, 400, 401 e 404 observados no Paperless real.*

## Estratégia escolhida

Foi escolhida **Dual-write + Backfill** para a projeção de busca:

1. Paperless permanece fonte de verdade e escreve no índice legado.
2. Uma futura integração envia cada documento confirmado ao Search por upsert.
3. `scripts/search_backfill.py` copia o histórico pela API do Paperless,
   preservando IDs, título, conteúdo e tags.
4. Contagens e consultas são comparadas antes de habilitar leitura moderna.
5. A UI continua no legado até IAM, consistência e SLOs serem aprovados.

Expand/Migrate/Contract não é a estratégia principal porque não há schema
compartilhado: SQLite é projeção separada e descartável. EMC continua útil para
contratos futuros, mas contrair PostgreSQL, mídia ou IAM seria prematuro.

O script inicia em dry-run. `--apply` faz upserts e grava manifesto JSONL após
cada sucesso. Reexecuções são seguras: `document_id` é chave primária e usa
`ON CONFLICT ... DO UPDATE`. O rollback lê IDs únicos do manifesto e chama
`DELETE /api/v1/search/index/{document_id}`; nunca apaga o Paperless.

![Backfill em dry-run](/assets/evidence/laboratorio-7/07-backfill-dry-run.png)

*EV-07 — execução segura com `read=0`, `indexed=0`, `failed=0`; não comprova migração de registros.*

## Riscos e mitigação

| Risco | Mitigação/estado |
|---|---|
| Exposição de documento sem permissão | Cutover bloqueado até Search aplicar IAM por objeto |
| Perda ou alteração autoritativa | Paperless continua fonte; backfill usa somente API e upsert |
| Duplicidade | Chave `document_id`, `ON CONFLICT DO UPDATE` e teste de repetição |
| Falha parcial | Manifesto gravado após cada sucesso e contadores de erro |
| Timeout/indisponibilidade OCR | Retry limitado, classificação de erro e fallback Tesseract |
| Schema incompatível | Pydantic, OpenAPI e versão de contrato explícita |
| Rollback amplo | DELETE restrito aos IDs únicos do manifesto; backup permanece obrigatório |

## Runbook de migração e rollback

### Pré-requisitos e janela

- Responsáveis: operador, responsável pelos dados e aprovador de negócio.
- Janela proposta: 2 horas de baixo uso mais 30 minutos de observação.
- Confirmar Compose saudável, espaço, tokens, NTP e corpus autorizado.
- Fazer backup consistente de PostgreSQL e mídia e testar restauração isolada;
  copiar `search.db` se ele já contiver projeções aceitas.
- Registrar contagem, IDs mínimo/máximo, hashes amostrais e consultas por perfil.

### Execução

1. `make modernized-up` e aguardar `make healthcheck` passar.
2. Configurar `PAPERLESS_URL`, `PAPERLESS_API_TOKEN`, `SEARCH_SERVICE_URL` e
   `SEARCH_SERVICE_TOKEN` sem imprimir valores.
3. Executar `make search-backfill-dry-run`; investigar `failed > 0`.
4. Executar `python3 scripts/search_backfill.py --apply --manifest <arquivo>`.
5. Comparar `read`/`indexed`, ausentes, duplicidades, título, OCR e tags; repetir
   o lote para provar idempotência.
6. Validar consultas e permissões. IAM ausente no Search bloqueia cutover da UI.
7. Após aprovação, habilitar dual-write em coorte pequena e manter o legado.

### Critérios de interrupção

- alteração/perda no Paperless, falha ou IDs divergentes;
- permissão que exponha documento não autorizado;
- erro de auth/contrato, indisponibilidade persistente ou p95 acima de 120%;
- volume acima de 80% ou crescimento inexplicado.

### Rollback

1. Desabilitar dual-write/roteamento novo; manter Paperless como caminho único.
2. Preservar manifesto, logs sanitizados, contagens e `search.db`.
3. Executar `python3 scripts/search_backfill.py --rollback --manifest <arquivo>`.
4. Confirmar `removed == requested`; reconciliar `404` em repetição.
5. Validar UI, API, OCR, PostgreSQL, mídia e índice legado.
6. Se dado autoritativo foi afetado, parar e restaurar PostgreSQL/mídia pelo
   backup testado; o rollback de projeção não serve para esse caso.

`OCR_ACL_ENABLED=false` e fallback contêm falhas de requisição, mas não revertem
OCR já persistido. Excluir Search reverte backfill, mas não corrige dual-write.

![Rollback controlado](/assets/evidence/laboratorio-7/09-rollback.png)

*EV-09 — projeção sintética removida com 204/corpo vazio; repetição retornou 404.*

## Matriz de testes e evidências

| ID | Integração | Cenário | Esperado | Obtido | Status | Evidência |
|---|---|---|---|---|---|---|
| FE-01 | SPA/API → Paperless | listar autenticado | 200 paginado | 200 | Passou | HTTP na stack, 15/11/2026 |
| FE-02 | SPA/API → Paperless | criar tag | 201 | 201 | Passou | tag temporária removida |
| FE-03 | SPA/API → Paperless | excluir tag | 204, corpo vazio | 204, 0 bytes | Passou | HTTP real |
| FE-04 | SPA/API → Paperless | tag inválida | 400 | 400 | Passou | HTTP real |
| FE-05 | SPA/API → Paperless | sem autenticação | 401 | 401 | Passou | healthcheck e HTTP |
| FE-06 | SPA/API → Paperless | tag removida | 404 | 404 | Passou | HTTP real |
| OCR-01 | ACL → OCR | auth, transformação, checksum, falhas/fallback | contrato/fallback válidos | 20 testes ACL/backfill | Passou | `test-poc.sh` |
| OCR-02 | OCR API | 200/400/401/404/500 e Pydantic | tipado | 7 testes | Passou | `make test` OCR |
| SEARCH-01 | cliente → Search | upsert, consulta, auth e persistência | 200/401, ID preservado | 5 testes | Passou | `make test` Search |
| SEARCH-02 | rollback → Search | apagar e repetir | 204 vazio; 404 | 204/0 bytes; 404 | Passou | contêiner real |
| MIG-01 | Paperless → backfill | dry-run | zero escrita/falha | read=0, indexed=0, failed=0 | Passou | rede interna |
| STACK-01 | Compose | UI, API, DB, broker, Celery e serviços | saudável | saudável após init | Passou | `make healthcheck` |

![Suíte de integração da ACL](/assets/evidence/laboratorio-7/02-testes-acl.png)

*EV-02 — vinte testes aprovados. Todas as onze evidências estão no [catálogo](laboratorio-7-evidencias).*

O primeiro healthcheck foi disparado durante migrations e falhou nas quatro
verificações dependentes do webserver. Após `init-complete` em 24 s, passou por
inteiro. Container `running` não equivale a aplicação pronta.

## Comandos reproduzíveis

```bash
cd capstone-paperless-ngx
./poc/scripts/test-poc.sh
docker compose --env-file .env -f docker/docker-compose.yml \
  -f docker/docker-compose.modernized.yml config --quiet
make modernized-up
make healthcheck
cd ../paperless-ocr-service && make test
cd ../paperless-search-service && make test
```

Não foram executados `down -v`, restauração de backup ou rollback do Paperless.
O rollback real usou somente a projeção `sd6-rollback-evidence`, removida.

## Critérios de aceitação e conclusão

Foram aceitos: Compose válido e saudável; suítes 20/7/5 sem falhas; contratos
Pydantic; HTTP 200/201/204/400/401/404; dry-run sem escrita; idempotência por
upsert/manifesto; rollback 204/404 restrito à projeção sintética. Os arquivos e
logs não contêm credenciais exibidas.

A entrega comprova os testes e o procedimento de migração em ambiente isolado,
mas não autoriza produção. Search ainda não aplica permissões por objeto,
reconciliação contínua está pendente, a UI permanece no legado e nenhuma
migração autoritativa foi executada. A participação individual também não é
inferida: os nomes e funções existentes não bastam como evidência de contribuição.
