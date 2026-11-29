# Observabilidade da integração modernizada

O [deploy do Laboratório 9](deployment.md#observabilidade) usa esta camada
como base e também coleta as métricas autenticadas e os spans do OCR,
além de CPU e memória dos dois microsserviços.

Este documento descreve como acompanhar o caminho integrado
**Paperless → ACL → OCR / Search Service**: como uma requisição é seguida do
monólito até o serviço (correlação), quais contadores existem, como ver tudo
num painel e quais limites disparam um alerta. A parte do Search Service
(logs, métricas e traces do próprio serviço) está no `README.md` do repositório
`paperless-search-service`.

## Visão geral

```
 Paperless (webserver + worker Celery)
   ├─ ACL de OCR   ── X-Request-ID, traceparent ──▶ ocr-service
   └─ ACL de busca ── X-Request-ID, traceparent ──▶ search-service ─▶ SQLite
        │ logs JSON (stderr) + spans OTLP (raiz da trace)   │ logs JSON, /metrics, spans OTLP
        ▼                                                    ▼
   make acl-stats / jq / docker compose logs      Alloy ─▶ Loki ─▶ Grafana
                                                  Alloy ─▶ métricas capstone_acl_* ─▶ Prometheus ─▶ Grafana
                                                  Jaeger (traces)        (Alloy lê o Docker por um proxy somente-leitura)
```

Duas camadas, de propósito:

| Camada | O que é | Quando usar |
| --- | --- | --- |
| **Sem infraestrutura extra** | `docker compose logs`, `jq` e [`scripts/acl_stats.py`](../scripts/acl_stats.py) (`make acl-stats`, `make acl-check`, `make trace`) | sempre; basta a stack modernizada de pé |
| **Camada opcional** ([`docker/docker-compose.observability.yml`](../docker/docker-compose.observability.yml)) | Loki + Alloy + Grafana + Prometheus + Jaeger, com painel, métricas e alertas prontos | demonstrações e investigação; `make observability-up` |

As ACLs rodam **dentro** do processo do Paperless (Django/Celery): não há um
`/metrics` nelas. Elas emitem **logs JSON** e, com um endpoint OTLP, **spans**.
Os contadores vêm dos logs (script e Loki) e, na camada opcional, o Alloy os
converte em métricas Prometheus (`capstone_acl_*`). O Search Service expõe
`/metrics` e envia spans (OpenTelemetry).

## Correlação: um identificador, todos os logs

Cada chamada de uma ACL a um serviço recebe um identificador, que aparece:

| Onde | Campo / cabeçalho |
| --- | --- |
| log de **toda** linha da ACL de OCR | `trace_id` (UUID com hífens, o `request_id` do contrato OCR) |
| cabeçalhos para o OCR | `X-Request-ID: <uuid>` e `traceparent: 00-<uuid sem hífens>-<span>-01` |
| log de **todo** evento da ACL de busca | `trace_id` (32 hexadecimais) |
| cabeçalhos para o Search Service | `X-Request-ID: <trace_id>` e `traceparent: 00-<trace_id>-<span>-01` |
| logs do Search Service | `request_id` e `trace_id` (e o mesmo valor no cabeçalho de resposta `X-Request-ID`) |
| logs do `ocr-service` | `trace_id` = o `X-Request-ID` recebido (o UUID da ACL), conferido no código do serviço e numa execução real |
| spans no Jaeger | trace id do `traceparent`; a raiz é o span da ACL (ver abaixo) |

Na busca, o `trace_id` nasce em `route_search_ids` e é **reutilizado** pelos
highlights da mesma requisição (`route_highlight_hits`), então a listagem e os
destaques de uma página aparecem sob o mesmo identificador. Retentativas
mantêm o `trace_id` e trocam apenas o span.

Um teste (`poc/tests/test_acl_correlation.py`) garante que nenhuma chamada de
`log_event` das ACLs omite o `trace_id`, que ele é o mesmo enviado nos
cabeçalhos e que os eventos de fallback e de configuração também o carregam.

### Seguir uma busca ou um documento

```bash
# 1) achar o trace_id de um fallback recente
docker compose --env-file .env -f docker/docker-compose.yml logs --no-log-prefix webserver \
  | jq -R -c 'fromjson? | select(.event=="search.routing.fallback_triggered")
              | {timestamp, trace_id, reason, error_code}'

# 2) linha do tempo dessa trace: monólito + OCR + Search Service
make trace ID=4bf92f3577b34da6a3ce929d0e0e4736
```

Exemplo de saída (formato real do `make trace`; os valores são ilustrativos):

```text
2026-11-19T10:00:00.050+00:00  paperless-search-acl   search.acl.attempt_succeeded   http_status=200 latency_ms=12
2026-11-19T10:00:00.052+00:00  search-service         request completed              method=GET path=/api/v1/search/query status=200 latency_ms=3.1
2026-11-19T10:00:00.060+00:00  paperless-search-acl   search.routing.request_routed  http_status=200 latency_ms=14
```

O mesmo identificador abre a trace no Jaeger
(`http://127.0.0.1:16686/trace/<trace_id sem hífens>`) e, no Grafana, o painel
**Linhas com o identificador** (variável `trace_id`).

## Traces: a ACL como raiz

Sem OpenTelemetry no monólito, o Jaeger mostrava o span do Search Service como
filho de um span que ninguém exportou (trace sem raiz). Agora as duas ACLs
exportam spans **quando há um endpoint OTLP** (`OTEL_EXPORTER_OTLP_ENDPOINT`; o
overlay de observabilidade o define para o webserver). Sem endpoint nada muda:
nenhum SDK é carregado e o `traceparent` enviado continua o sintético de antes.

```text
search.route                      paperless-search-acl   (raiz; trace id = o do log)
  └─ search.acl.request           paperless-search-acl   (uma por tentativa; retries numerados)
       └─ GET /api/v1/search/query   search-service
            └─ sqlite search         search-service

ocr.acl.process                   paperless-ocr-acl      (raiz; trace id = UUID do request_id)
  └─ ocr.acl.request              paperless-ocr-acl      (uma por tentativa)
```

- O **trace id é o mesmo dos logs** (um gerador de ids próprio da ACL faz a raiz
  nascer com ele), então `make trace`, o Loki e o Jaeger se cruzam pelo mesmo
  identificador, e o `traceparent` enviado ao serviço é o do span real da
  tentativa: o serviço vira filho dele.
- O resultado fica na raiz: `search.outcome` (`routed`, `fallback_service_error`,
  `fallback_empty_result`), `search.attempts`, `ocr.source`, `ocr.fallback`;
  falhas marcam o span com `error.type`. Só identificadores e contagens: nunca o
  texto da busca, cabeçalhos ou tokens.
- **Opcional e sem peso:** o SDK vem pelo extra `[otel]` (`pip install
  paperless-search-acl[otel]`, já na imagem do webserver). Com o endpoint definido
  e o SDK ausente, a ACL registra um aviso uma vez e segue sem spans.
- **Celery:** o Paperless roda uma tarefa por processo-filho
  (`CELERY_WORKER_MAX_TASKS_PER_CHILD = 1`) e o filho sai sem executar `atexit`;
  sem um `flush` explícito os spans do OCR se perdiam. O parser da ACL de OCR
  descarrega os spans ao fim de cada `parse` (no-op sem tracing).
- `make observability-smoke` sobe o Search Service real e um Jaeger real, faz uma
  busca pela ACL real e **confere a árvore acima** (sai com 1 se faltar a raiz).

## Contadores derivados dos logs

`make acl-stats` (janela `SINCE=1h`, padrão) lê os logs do `webserver` e calcula:

| Contador | Eventos usados | Significado |
| --- | --- | --- |
| **OCR: sucesso** | `acl.ocr.succeeded` | documento processado pelo serviço OCR |
| **OCR: fallback para o legado** | `acl.ocr.fallback_triggered` | serviço falhou e o Tesseract legado assumiu |
| OCR: falha sem fallback | `acl.ocr.failed` | falha com `OCR_ACL_FALLBACK_ENABLED=false` |
| **OCR: latência** | `acl.ocr.attempt_succeeded` / `attempt_failed` (`latency_ms`) | p50, p95 e máximo de uma tentativa HTTP |
| **Busca: roteada com sucesso** | `search.routing.request_routed` | consulta respondida pelo Search Service |
| **Busca: fallback para o legado** | `search.routing.fallback_triggered` (`reason`) | `service_error` (falha do serviço) ou `empty_result` (índice sem resposta útil) |
| **Busca: taxa de falha** | `service_error` ÷ (roteadas + fallbacks) | `empty_result` **não** conta como falha |
| **Busca: latência** | `search.acl.attempt_succeeded` / `attempt_failed` | p50, p95 e máximo de uma tentativa HTTP |
| Códigos de erro | `error_code` dos eventos de falha | `ocr_timeout`, `search_unavailable`, ... |

```text
$ make acl-stats SINCE=15m
ACL de OCR
  documentos            6
  sucesso               4
  fallback p/ legado    2  (33.3%)
  tentativas ok/falha   4/2
  latência p50/p95/máx  1400 ms / 30000 ms / 30000 ms
ACL de busca
  buscas                8
  roteadas ao serviço   7
  fallback p/ legado    1  (erro do serviço 1, resultado vazio 0)
  taxa de falha         12.5%
  ...
```

Na camada opcional o Alloy converte esses mesmos eventos em métricas Prometheus
(coletadas em `alloy:12345`): `capstone_acl_events_total{service,event,error_code,reason}`
e o histograma `capstone_acl_attempt_latency_ms`. É o que alimenta os alertas
`Acl*` do Prometheus (abaixo).

`scripts/acl_stats.py --json` devolve o mesmo em JSON; lê também arquivos e
stdin (`docker compose logs ... | scripts/acl_stats.py`). Os nomes de evento que
o script, o painel e estes docs usam são conferidos contra o código das ACLs por
`poc/tests/test_observability_files.py`.

## Consultas salvas

### `docker compose logs` + `jq` (sem infraestrutura extra)

Linhas que não são JSON (s6, gunicorn, Celery) são ignoradas por `fromjson?`.
Prefixe com `docker compose --env-file .env -f docker/docker-compose.yml logs --no-log-prefix --since 1h webserver`:

```bash
# fallbacks da busca, com o motivo e o código de erro
... | jq -R -c 'fromjson? | select(.event=="search.routing.fallback_triggered")
                | {timestamp, trace_id, reason, error_code, http_status, latency_ms}'

# tudo o que aconteceu numa trace
... | jq -R -c --arg t "$TRACE" 'fromjson? | select(.trace_id==$t)
                | {timestamp, event, http_status, latency_ms}'

# documentos que caíram no Tesseract legado
... | jq -R -r 'fromjson? | select(.event=="acl.ocr.fallback_triggered")
                | [.timestamp, .trace_id, .error_code] | @tsv'

# p95 da latência das tentativas ao Search Service
... | jq -R -s -c '[split("\n")[] | fromjson?
                | select(.event=="search.acl.attempt_succeeded" or .event=="search.acl.attempt_failed")
                | .latency_ms] | sort | {n: length, p95: .[((length*0.95)|ceil)-1]}'

# avisos e erros das ACLs, agrupados
... | jq -R -c 'fromjson? | select(.level=="WARNING" or .level=="ERROR")
                | {service, event, error_code}' | sort | uniq -c
```

### LogQL (Grafana → Explore → Loki)

Os rótulos `service`, `level`, `logger`, `event`, `error_code`, `reason` e
`compose_service` existem no Loki; `trace_id` **não** é rótulo (alta
cardinalidade): filtra-se pela linha.

```logql
# fallbacks da busca nos últimos minutos
sum by (reason) (count_over_time({service="paperless-search-acl", event="search.routing.fallback_triggered"}[5m]))

# uma trace em todos os serviços
{compose_service=~"webserver|search-service|ocr-service"} |= "4bf92f3577b34da6a3ce929d0e0e4736"

# p95 da latência das tentativas ao OCR
quantile_over_time(0.95, {service="paperless-ocr-acl", event=~"acl.ocr.attempt_(succeeded|failed)"} | json | unwrap latency_ms [5m])

# taxa de fallback do OCR (%) na última hora
100 * sum(count_over_time({service="paperless-ocr-acl", event="acl.ocr.fallback_triggered"}[1h]))
    / sum(count_over_time({service="paperless-ocr-acl", event=~"acl.ocr.(succeeded|fallback_triggered|failed)"}[1h]))
```

## Painel (Grafana)

```bash
# GRAFANA_ADMIN_PASSWORD no .env (o .env.example traz um valor de exemplo)
make observability-up
```

| Serviço | Endereço |
| --- | --- |
| Grafana (painel **Capstone → Integração modernizada**) | http://127.0.0.1:3000 (`admin` / `GRAFANA_ADMIN_PASSWORD`) |
| Prometheus | http://127.0.0.1:9090 |
| Jaeger | http://127.0.0.1:16686 |

O painel (`docker/observability/grafana/dashboards/modernized-integration.json`,
provisionado automaticamente) tem:

- **Resumo (1 h):** % de fallback do OCR, % de falhas da busca, % de 5xx e estado do storage do Search Service, com cores nos limites de alerta;
- **ACL de OCR:** documentos por desfecho e latência p50/p95 das tentativas (linha vermelha = limite);
- **ACL de busca:** buscas por desfecho/motivo e latência p50/p95;
- **Códigos de erro** das duas ACLs;
- **Search Service (Prometheus):** requisições por status, latência p50/p95/p99, operações de índice, consultas sem resultado;
- **Seguir uma busca ou documento:** logs de monólito, OCR e Search Service que contêm o `trace_id` digitado, e os últimos WARNING/ERROR.

Como funciona: o **Alloy** lê os logs dos contêineres do projeto Compose,
extrai o JSON de cada linha (as da ACL de OCR chegam do Celery com um prefixo
`[data] [WARNING] [celery.redirected] [id] {...}`, que é removido: o Loki guarda
só o objeto), cria rótulos de baixa cardinalidade e envia ao **Loki** (retenção de
72 h). O mesmo estágio gera as métricas `capstone_acl_*`. O **Prometheus** coleta
`search-service:8002/metrics` e `alloy:12345/metrics` e avalia
`docker/observability/alerts.yml`; o Search Service e as ACLs exportam spans ao
**Jaeger** (`OTEL_EXPORTER_OTLP_ENDPOINT`).

### Segurança da camada

- O socket do Docker **não** é montado no Alloy. Um `docker-socket-proxy` o lê
  somente-leitura e libera só `GET /containers/*` e `/networks`; `POST` (criar,
  iniciar, `exec`), `/images`, `/volumes` e `/info` respondem 403 (verificado). O
  proxy fica numa rede `internal`, visível só ao Alloy, sem porta publicada.
- O Alloy roda como usuário não-root (uid 473), sem capabilities e com
  `no-new-privileges`.
- Limite que permanece: `GET /containers/<id>/json` mostra o ambiente do contêiner
  (inclusive tokens). Quem controlar o Alloy lê esses segredos, ainda que não
  consiga iniciar nada. É um risco aceitável numa demonstração, não em produção.
- As portas dos painéis ficam em `127.0.0.1`; o Loki não tem autenticação e só é
  alcançável pela rede interna. **Não use esta camada em produção.**

## Validação

O que foi executado de verdade (não só configurado), numa stack completa — Paperless
3.2.1, PostgreSQL, Valkey, `ocr-service` e `search-service` reais, mais a camada
de observabilidade:

- um documento enviado pela API foi processado pelo OCR real através da ACL (e o
  texto extraído apareceu no Paperless); o backfill real o indexou; uma busca pela
  API do Paperless foi roteada ao Search Service;
- o `trace_id` do mesmo documento/busca apareceu nos logs do monólito, do
  `ocr-service` e do `search-service`, e `make trace ID=...` juntou as três origens;
- no Jaeger, a trace da busca tem a raiz `search.route` (paperless-search-acl) com
  o serviço e o SQLite como descendentes, e a do OCR tem `ocr.acl.process` na raiz;
- `make healthcheck` passou inteiro; com o OCR e o Search Service parados, falhou
  nas 5 verificações novas e voltou a passar ao religá-los;
- com os dois serviços parados, as buscas continuaram respondendo (legado) e o
  upload foi processado pelo Tesseract legado; o fallback apareceu em `make
  acl-stats` (50 % de falhas de busca, `search_unavailable`, `ocr_unavailable`),
  nos painéis e nas métricas do Prometheus, e `acl_stats --check` acusou;
- todas as consultas do painel foram executadas contra o Loki/Prometheus com dados
  reais, e o painel carregou provisionado no Grafana.

Dois defeitos só apareceram nessa execução real e foram corrigidos: o prefixo do
Celery nas linhas da ACL de OCR (o Alloy as ignorava) e a perda dos spans do OCR
(o filho Celery sai sem `atexit`).

## Healthcheck ponta a ponta

`make healthcheck` (`scripts/healthcheck.sh`) já verificava contêineres, UI/API,
PostgreSQL, Valkey, Celery e, se ativos, Tika e Gotenberg. Agora também verifica
os serviços da stack modernizada **a partir do webserver** — o mesmo caminho de
rede e a mesma identidade que as ACLs usam:

| Verificação | Falha quando |
| --- | --- |
| `ocr-service` em `running/healthy` e `GET /api/v1/ocr/health` | o serviço caiu, não está saudável ou a rede `backend` não o alcança |
| `search-service` em `running/healthy` e `GET /health` com `"status":"ok"` | storage SQLite indisponível ou serviço fora do ar |
| consulta autenticada em `/api/v1/search/query` com o `SEARCH_SERVICE_TOKEN` do webserver | token recusado (401/403) ou serviço sem token (503): é o que a ACL sentiria |
| `/metrics` do Search Service | só **avisa** (versões sem observabilidade ou desativado) |

Sem os serviços modernizados o passo apenas informa e segue;
`HEALTHCHECK_REQUIRE_MODERNIZED=1 make healthcheck` o torna obrigatório (útil em
CI/demonstração). O segredo nunca é impresso: a consulta roda dentro do contêiner.

## Limites de alerta

O alerta pode ser **manual** — `make acl-check` (código de saída 1 quando um
limite é ultrapassado, ideal para `cron`) e o painel, cujas cores e linhas
vermelhas usam os mesmos números — ou **automático** na camada opcional: o
Prometheus avalia sozinho os alertas do Search Service e os das ACLs
(`AclOcrFallbackRateHigh`, `AclSearchFailureRateHigh`, `AclOcrLatencyP95High`,
`AclSearchLatencyP95High`), calculados sobre as métricas `capstone_acl_*`. O
Prometheus só **avalia** os alertas: não há Alertmanager, então nada é enviado a
ninguém (veja-os em http://127.0.0.1:9090/alerts).

| Sinal | Aviso | Crítico | Onde | O que significa / o que fazer |
| --- | --- | --- | --- | --- |
| **Fallback do OCR** (documentos no Tesseract ÷ documentos) | > 10 % por 15 min | > 30 % | `make acl-check`, painel, Prometheus `AclOcrFallbackRateHigh` | o serviço OCR está falhando ou lento: ver `make trace`, `make logs SERVICE=ocr-service` |
| **p95 de uma tentativa ao OCR** | > 15 s por 10 min | timeout (30 s) | `make acl-check`, painel, Prometheus `AclOcrLatencyP95High` | OCR sobrecarregado; o timeout padrão é 30 s (`OCR_ACL_TIMEOUT_SECONDS`) |
| **Falha da busca** (`service_error` ÷ buscas roteadas) | > 5 % por 10 min | > 15 % | `make acl-check`, painel, Prometheus `AclSearchFailureRateHigh` | Search Service indisponível: o usuário continua vendo resultados (legado), mas sem o novo índice |
| **p95 de uma tentativa à busca** | > 500 ms por 10 min | > 2 s | `make acl-check`, painel, Prometheus `AclSearchLatencyP95High` | SLO da busca; comparar com a latência do serviço no Prometheus |
| **5xx do Search Service** | > 5 % por 5 min | — | Prometheus `SearchHighErrorRate` | erro no serviço, não na ACL |
| **p95 da consulta no Search Service** | > 500 ms por 10 min | — | Prometheus `SearchQueryLatencyP95High` | SLO do serviço |
| **Storage do Search Service** | `search_storage_up == 0` por 1 min | — | Prometheus `SearchStorageDown` | SQLite inacessível |
| **Serviço sem coleta** | `up == 0` por 2 min | — | Prometheus `SearchServiceDown` | serviço fora do ar ou rede |
| **Resultado vazio** (`empty_result`) | informativo | — | painel | índice vazio ou desatualizado (rodar o backfill); **não** é falha |

`acl-check` usa o limite de **aviso** (primeira coluna); o painel pinta o estado
crítico. Ele só avalia um limite com **pelo menos 10 amostras** na janela
(`--min-events`), para que dois erros numa janela quase vazia não disparem falso
alarme. Os limites são ajustáveis (`--ocr-fallback-rate 0.2`,
`--search-p95-ms 800`...); `scripts/acl_stats.py --help` lista todos.

```bash
# alerta manual a cada 5 minutos (crontab)
*/5 * * * * cd /caminho/do/repo && make acl-check SINCE=15m || echo "ACL fora dos limites" | mail -s capstone ops@example.com
```

## Limitações conhecidas

- **Na camada base, o trace do OCR termina na ACL.** O overlay do Lab 9
  configura o endpoint OTLP também no `ocr-service`, que exporta spans sob
  `ocr.acl.request` na revisão fixada em `prototype/ci-cd/services.lock`.
- **Fallback lento quando o serviço cai.** Com o Search Service parado, cada busca
  levou ~13 s até cair no legado (três tentativas com timeout de conexão e
  backoff, sem disjuntor). O painel e `acl_stats --check` mostram o p95 das
  tentativas, mas reduzir esse custo (menos tentativas, disjuntor) é decisão de
  roteamento, não de observabilidade.
- **Primeiro evento de uma série.** Um contador do Prometheus nasce no primeiro
  evento; `increase()`/`rate()` só enxergam a série a partir do segundo, então a
  primeira falha de um tipo novo não aparece sozinha nos alertas (os alertas
  usam janelas de 10–15 min com tráfego contínuo).
- **Estado do Alloy e do Loki.** As métricas `capstone_acl_*` vivem na memória do
  Alloy e zeram ao reiniciá-lo; o Loki guarda 72 h. Para histórico, use um
  armazenamento de verdade.
- **Janela dos logs.** `make acl-stats` lê o que o Docker ainda guarda (`json-file`
  com rotação) e perde o que estava num contêiner recriado.
- **Sem Alertmanager.** Os alertas do Prometheus são avaliados, não entregues.
- **Jaeger no Grafana.** O botão *Save & test* da fonte de dados Jaeger mostra
  "Plugin unavailable" nesta versão do Grafana (o teste de saúde não existe para
  esse tipo); as consultas pelo proxy da fonte funcionam. O Jaeger também tem a
  própria interface em http://127.0.0.1:16686.
- **CI.** O pipeline `.gitlab-ci.yml` ainda não rodou no GitLab. Os jobs `lint`,
  `compose` e `test` foram executados localmente nas imagens da CI (`python:3.13`,
  `docker:cli`) a partir de um checkout limpo, e `poc/tests/test_gitlab_ci.py`
  fixa as regras do GitLab que já recusaram pipelines (imagem no topo e em
  `default:`, `cache:key:files` > 2, nomes reservados), que nem o JSON Schema
  oficial acusa.
