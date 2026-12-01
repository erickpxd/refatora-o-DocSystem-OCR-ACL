---
title: laboratorio-7-evidencias
---

# Laboratório 7 — catálogo de evidências das atividades em grupo

Evidências coletadas em 15/11/2026 após `git fetch --all --prune`. Cada PNG foi
capturado pelo Chrome headless a partir do log bruto vinculado na respectiva
evidência. A renderização remove códigos ANSI e metadados do gravador,
preservando os resultados.

| ID | Arquivo da captura | O que mostra | Requisito comprovado | Resultado |
|---|---|---|---|---|
| EV-01 | [01-ambiente-docker.png](/assets/evidence/laboratorio-7/01-ambiente-docker.png) | Healthcheck e cinco contêineres saudáveis | Infraestrutura e serviços em execução | Passou |
| EV-02 | [02-testes-acl.png](/assets/evidence/laboratorio-7/02-testes-acl.png) | Suíte ACL/contratos/backfill | Backend moderno ↔ ACL | 20 passaram |
| EV-03 | [03-testes-ocr.png](/assets/evidence/laboratorio-7/03-testes-ocr.png) | Suíte Docker do OCR | Contratos HTTP e erros do OCR | 7 passaram |
| EV-04 | [04-testes-search.png](/assets/evidence/laboratorio-7/04-testes-search.png) | Suíte Docker do Search | Endpoints, persistência, 204/404 | 5 passaram |
| EV-05 | [05-respostas-http-reais.png](/assets/evidence/laboratorio-7/05-respostas-http-reais.png) | Requisições ao Paperless real | HTTP 200/201/204/400/401/404 | Passou |
| EV-06 | [06-validacao-pydantic.png](/assets/evidence/laboratorio-7/06-validacao-pydantic.png) | `model_validate` e nomes dos sete testes | Schema, tipos e envelopes de erro | Passou |
| EV-07 | [07-backfill-dry-run.png](/assets/evidence/laboratorio-7/07-backfill-dry-run.png) | Execução segura do backfill | Procedimento sem escrita autoritativa | 0/0/0 |
| EV-08 | [08-idempotencia-manifesto.png](/assets/evidence/laboratorio-7/08-idempotencia-manifesto.png) | Upsert, manifesto e três testes focados | Idempotência e rastreabilidade | 3 passaram |
| EV-09 | [09-rollback.png](/assets/evidence/laboratorio-7/09-rollback.png) | Criação e remoção de projeção sintética | Rollback 204 vazio e repetição 404 | Passou |
| EV-10 | [10-validacao-compose.png](/assets/evidence/laboratorio-7/10-validacao-compose.png) | `compose config --quiet` | Consistência da infraestrutura declarada | Passou |
| EV-11 | [11-git-repositorios.png](/assets/evidence/laboratorio-7/11-git-repositorios.png) | Fetch, branches, commits e estado local | Rastreabilidade da versão testada | Passou |

## Detalhes por evidência

### EV-01 — Ambiente Docker

- Comando: `make healthcheck` seguido de `docker compose ... ps`.
- Esperado: Paperless, PostgreSQL, Valkey, OCR e Search saudáveis; Celery ativo.
- Obtido: cinco contêineres `healthy`, UI HTTP 200 e API não autenticada 401.
- Rubrica: integração da infraestrutura e disponibilidade.
- Limitação: demonstra saúde no instante da captura, não disponibilidade contínua.
- Log: [01-ambiente-docker.log](/assets/evidence/laboratorio-7/logs/01-ambiente-docker.log).

### EV-02 — Integração Backend ↔ ACL

- Comando: `./poc/scripts/test-poc.sh`.
- Esperado: contratos, mapeamentos, timeout, indisponibilidade, resposta inválida
  e fallback aprovados.
- Obtido: `20 passed`; um aviso de depreciação do TestClient, sem falhas.
- Rubrica: comunicação Backend/ACL e tratamento de falhas.
- Limitação: parte dos cenários usa transporte HTTP controlado; a saúde da stack
  real está separadamente em EV-01.
- Log: [02-testes-acl.log](/assets/evidence/laboratorio-7/logs/02-testes-acl.log).

### EV-03 — OCR Service

- Comando: `make test` em `paperless-ocr-service`.
- Esperado: suíte executada na imagem Python 3.12 do serviço.
- Obtido: `7 passed`; inclui 400, 401, 404 e 500 controlado.
- Rubrica: contrato HTTP do OCR e respostas negativas.
- Limitação: o erro 500 é induzido no motor em ambiente de teste, não na stack
  persistente.
- Log: [03-testes-ocr.log](/assets/evidence/laboratorio-7/logs/03-testes-ocr.log).

### EV-04 — Search Service

- Comando: `make test` em `paperless-search-service`.
- Esperado: indexação, busca, autenticação, persistência e DELETE testados.
- Obtido: `5 passed`.
- Rubrica: respostas HTTP do backend moderno e rollback de projeção.
- Limitação: Search ainda não recebe tráfego da SPA nem aplica IAM por objeto.
- Log: [04-testes-search.log](/assets/evidence/laboratorio-7/logs/04-testes-search.log).

### EV-05 — HTTP real

- Comando: `./scripts/evidence-http-statuses.sh`.
- Esperado: 200, 201, 204 sem corpo, 400, 401 e 404 no Paperless real.
- Obtido: todos os códigos esperados; `body_bytes=0` no 204.
- Rubrica: Frontend ↔ Backend e contratos positivos/negativos.
- Limitação: usa superusuário técnico efêmero e recurso tag; ambos são apagados
  pelo `trap` ao terminar.
- Log: [05-respostas-http-reais.log](/assets/evidence/laboratorio-7/logs/05-respostas-http-reais.log).

### EV-06 — Schemas Pydantic

- Comando: busca por `model_validate` e `pytest -vv tests/test_ocr_api.py` dentro
  da imagem de teste do OCR.
- Esperado: `OcrResult` e `ErrorEnvelope` validarem sucesso e erros.
- Obtido: cinco chamadas explícitas a `model_validate` e sete testes aprovados,
  incluindo `typed_400` e `typed_500`.
- Rubrica: validação automática de payload, campos e tipos.
- Limitação: a resposta 404 é o envelope padrão do FastAPI, não `ErrorEnvelope`.
- Log: [06-validacao-pydantic.log](/assets/evidence/laboratorio-7/logs/06-validacao-pydantic.log).

### EV-07 — Backfill dry-run

- Comando: `./scripts/evidence-backfill-dry-run.sh`.
- Esperado: ler sem gravar no Search e sem falhas.
- Obtido: `read=0`, `indexed=0`, `failed=0`.
- Rubrica: mecanismo seguro de backfill.
- Limitação: comprova a execução do procedimento, mas **não comprova migração
  efetiva**, pois o acervo isolado estava vazio.
- Log: [07-backfill-dry-run.log](/assets/evidence/laboratorio-7/logs/07-backfill-dry-run.log).

### EV-08 — Idempotência e manifesto

- Comando: busca das garantias no código e
  `pytest -vv poc/tests/test_search_backfill.py`.
- Esperado: dry-run sem escrita, repetição por upsert e rollback limitado aos
  IDs únicos do manifesto.
- Obtido: três testes aprovados; `ON CONFLICT(document_id) DO UPDATE` e JSONL
  aparecem na evidência.
- Rubrica: idempotência, prevenção de duplicidade e rastreabilidade.
- Limitação: teste usa cliente controlado; o DELETE real é comprovado em EV-09.
- Log: [08-idempotencia-manifesto.log](/assets/evidence/laboratorio-7/logs/08-idempotencia-manifesto.log).

### EV-09 — Rollback controlado

- Comando: `./scripts/evidence-search-rollback.sh`.
- Esperado: indexar somente `sd6-rollback-evidence`, remover com 204 vazio e
  obter 404 na repetição.
- Obtido: `200`, `204 body_bytes=0` e `404 document_not_found`.
- Rubrica: reversão, repetição e controle do escopo.
- Limitação: reverte projeção SQLite; não é restauração de PostgreSQL/mídia.
- Log: [09-rollback.log](/assets/evidence/laboratorio-7/logs/09-rollback.log).

### EV-10 — Docker Compose

- Comando: `docker compose --env-file .env -f docker/docker-compose.yml -f
  docker/docker-compose.modernized.yml config --quiet`.
- Esperado: exit code 0 e nenhuma inconsistência.
- Obtido: `OK: configuração Compose válida, sem erros`.
- Rubrica: reprodutibilidade da infraestrutura.
- Limitação: valida sintaxe/interpolação; EV-01 comprova execução.
- Log: [10-validacao-compose.log](/assets/evidence/laboratorio-7/logs/10-validacao-compose.log).

### EV-11 — Git e organização

- Comando: `./scripts/evidence-git-context.sh`.
- Esperado: fetch concluído, commits/branches identificados e alterações locais
  preservadas.
- Obtido: cinco repositórios atualizados; nenhuma alteração local descartada.
- Rubrica: rastreabilidade e organização da entrega.
- Limitação: não houve commit nem push; a imagem registra corretamente arquivos
  modificados e não rastreados.
- Log: [11-git-repositorios.log](/assets/evidence/laboratorio-7/logs/11-git-repositorios.log).

## Referências Git selecionadas

| Repositório | Branch atual | Referência relevante | Diferenças após fetch | Ação |
|---|---|---|---|---|
| capstone-paperless-ngx | `develop` | `feat/lab7-integration-migration` e correções de evidência | A branch histórica `origin/Lab6-atividade-1`, rotulada incorretamente, mantém uma PoC Search incompatível | Merge Lab 7 publicado |
| paperless-ocr-service | `develop` | `test/lab7-http-contracts` | Branch anterior Lab 6 foi revertida e substituída | Merge Lab 7 publicado |
| paperless-search-service | `develop` | `feat/lab7-projection-rollback` | Branch anterior Lab 6 foi revertida e substituída | Merge Lab 7 publicado |
| winx.wiki | `develop` | `lab7-delivery-docs` | Documentação Lab 6 foi revertida e renomeada integralmente | Merge Lab 7 publicado |
| paperless-ngx-source-v3.2.1 | tag `v3.2.1` (`7575d60`) | tag fixa analisada | Upstream evoluiu, mas trocar versão quebraria a referência da ACL | Apenas fetch |

## Verificação da rubrica

| Critério | Classificação | Evidência/justificativa |
|---|---|---|
| Frontend ↔ Backend: HTTP | ATENDIDO | EV-05 cobre 200/201/204/400/401/404 reais |
| Frontend ↔ Backend: schemas | ATENDIDO | EV-06 e response models Pydantic |
| Backend ↔ ACL | ATENDIDO | EV-02 cobre contrato, mapeamento e falhas |
| Migração: estratégia e transição | PARCIALMENTE ATENDIDO | Dual-write + backfill/runbook definidos; cutover não executado |
| Migração: idempotência | ATENDIDO | EV-08, upsert e manifesto |
| Migração: consistência real de acervo | PARCIALMENTE ATENDIDO | Dry-run vazio; sem registros autoritativos migrados |
| Rollback | ATENDIDO | EV-09 para projeção; restauração autoritativa permanece em runbook |
| Documentação e matriz | ATENDIDO | Relatório, catálogo, logs e 11 PNGs |
| Participação da equipe | NÃO ATENDIDO / NÃO VERIFICÁVEL | Há nomes/funções no README, mas estas evidências não provam contribuição individual; nenhuma informação foi inventada |

Persistem como bloqueios técnicos: IAM por objeto ausente no Search, cutover da
UI não autorizado, reconciliação contínua pendente e migração autoritativa não
executada.
