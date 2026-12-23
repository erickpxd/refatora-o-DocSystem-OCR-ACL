# Roteamento de buscas para o Search Service (Issue 9)

Este documento descreve a fronteira de busca do monólito depois da Issue 9:
quando uma consulta da UI/API vai para o **Search Service**, quando fica no
**índice Tantivy legado**, o que acontece quando o serviço falha e quais
limitações já são conhecidas. É a fonte de verdade do roteamento — os
diagramas C4 e de sequência abaixo refletem o comportamento implementado.

Código: [`poc/search_acl/`](../poc/search_acl/) (pacote `paperless_search_acl`).
Testes: [`poc/tests/test_search_acl.py`](../poc/tests/test_search_acl.py)
(unitários) e
[`poc/tests/test_search_acl_matrix.py`](../poc/tests/test_search_acl_matrix.py)
(matriz da Issue 4 contra o Tantivy real).

## Fronteira

O monólito continua sendo a fachada única do usuário: a UI e a API DRF não
mudam. A costura é interna — uma `AppConfig` do Django
(`paperless_search_acl.apps.SearchAclAppConfig`, registrada via
`PAPERLESS_APPS`) envolve dois métodos de **leitura** da classe
`TantivyBackend` no `ready()`:

| Método envolvido | Chamado por | Roteável? |
| --- | --- | --- |
| `TantivyBackend.search_ids` | `UnifiedSearchViewSet` (`?text=`, `?query=`, `?title_search=`), `GlobalSearchView`, seleção do bulk edit | sim, pela política abaixo |
| `TantivyBackend.highlight_hits` | `UnifiedSearchViewSet` (score/rank/highlights da página) | sim, reutiliza a resposta da mesma requisição (cache por thread, TTL 10 s) |
| `batch_update` / `add_or_update` / `remove` / `rebuild` | indexação (escrita) | **não** — 100% legado |
| `autocomplete`, `more_like_this_ids` | autocomplete e "mais parecidos" | **não** — sem contrato no serviço |

Com a flag `SEARCH_ACL_ENABLED=false` (padrão) o envelopamento repassa tudo ao
método original **sem nenhuma chamada HTTP** — o comportamento é o do monólito
puro, comprovado por teste contra o método original (oráculo).

## Contrato com o Search Service

`GET {SEARCH_ACL_ENDPOINT}` (padrão `http://search-service:8002/api/v1/search/query`)

- Cabeçalho: `Authorization: Bearer ${SEARCH_SERVICE_TOKEN}` (mesmo token do
  backfill — identidade de serviço, sem redesign de IAM);
- Query params: `q` (texto cru da consulta) e `limit` (limitado ao teto do
  contrato, `100`);
- Resposta: `{"total": n, "results": [{"document_id": "<id-str>", "title",
  "score", "snippet"}]}` — o cliente valida `document_id` numérico e
  Content-Type JSON, senão trata como resposta inválida e aciona o fallback.

Os IDs voltam na ordem de relevância do serviço e são devolvidos ao
`UnifiedSearchViewSet` no formato normal (`list[int]`): a **paginação continua
no monólito** (`TantivyRelevanceList`), os highlights são construídos a partir
do `snippet` com as mesmas tags `<b>` do Tantivy (a UI estiliza `b`/`.match` em
`document-card-large`) e o score é o do serviço (contagem, conceito diferente
do BM25 — ver limitações).

### Correlação e observabilidade

Cada consulta roteada recebe um `trace_id` (32 hexadecimais) que vai em todos os
eventos de log da ACL, no cabeçalho `X-Request-ID` e dentro de `traceparent`; o
Search Service o registra nos próprios logs e spans. Os eventos
`search.routing.*` e `search.acl.*` alimentam os contadores de sucesso,
fallback e latência da busca — ver [`observability.md`](observability.md).

### Permissões continuam no monólito

O Search Service **não tem IAM**: ele devolve todos os IDs que casam a
consulta. O corte por permissão acontece como sempre aconteceu:

1. legado: o próprio `search_ids` aplica o filtro do índice (`owner_id`,
   `viewer_id`, `viewer_group_id`);
2. roteado: o `UnifiedSearchViewSet` intersecta os IDs recebidos com o
   queryset visível do usuário (`intersect_and_order`) — nenhum documento
   invisível chega à resposta.

O caso de permissão da matriz de testes prova os dois lados: o serviço devolve
o documento do dono errado e o consumidor o remove.

## Variáveis de ambiente

| Variável | Padrão | Efeito |
| --- | --- | --- |
| `SEARCH_ACL_ENABLED` | `false` | flag mestra: off = legado puro sem HTTP; on = política abaixo decide |
| `SEARCH_ACL_ENDPOINT` | `http://search-service:8002/api/v1/search/query` | URL da consulta |
| `SEARCH_SERVICE_TOKEN` | — (obrigatória com flag on) | Bearer token do serviço |
| `SEARCH_ACL_TIMEOUT_SECONDS` | `5` | timeout por tentativa |
| `SEARCH_ACL_CONNECT_TIMEOUT_SECONDS` | `2` | timeout de conexão por tentativa |
| `SEARCH_ACL_MAX_RESPONSE_BYTES` | `1048576` | teto do corpo de resposta |
| `SEARCH_ACL_MAX_ATTEMPTS` | `3` | tentativas para falhas transitórias (429/5xx/timeout de conexão) |
| `SEARCH_ACL_RETRY_BACKOFF_SECONDS` | `0.5` | base do backoff exponencial |
| `SEARCH_ACL_MAX_RESULTS` | `100` | IDs buscados por consulta (teto do contrato = 100) |
| `SEARCH_ACL_FALLBACK_ENABLED` | `true` | falha após retries → índice legado; `false` → erro explícito propagado |
| `SEARCH_ACL_FALLBACK_ON_EMPTY` | `true` | resposta vazia do serviço → índice legado |
| `PAPERLESS_APPS` | `paperless_search_acl.apps.SearchAclAppConfig` | registra a AppConfig (mecanismo nativo do Paperless) |

Configuração inválida nunca derruba a UI: o roteador registra
`search.routing.config_error` e segue pelo legado.
Todas as variáveis estão em [`.env.example`](../.env.example) e no
[`docker-compose.modernized.yml`](../docker/docker-compose.modernized.yml)
(flag padrão `false`; rollback = desligar a flag e reiniciar o webserver).

## Política de roteamento

Uma consulta só vai ao serviço quando **todos** os itens valem
(`paperless_search_acl.policy.should_route`), aplicados antes de qualquer HTTP:

| # | Condição | Situação |
| --- | --- | --- |
| 1 | `sort_field` definido (ex.: `ordering=created`) | legado — serviço só ordena por relevância |
| 2 | consulta vazia/só espaços | legado — serviço retornaria zero termos |
| 3 | modo `query` com gramática avançada (`tag:x`, `AND`/`OR`/`NOT`, aspas, curingas, `campo:`, intervalos) | legado — o serviço não interpreta gramática |
| 4 | a consulta (após `strip`) **não** é um único token ASCII alfanumérico (`[A-Za-z0-9]+`) | legado — ver divergências abaixo |
| 5 | `more_like_id` / autocomplete | nunca chegam ao roteador (100% legados) |
| — | tudo o mais (um token ASCII simples) | **roteado** ao Search Service |

Exemplos roteáveis em qualquer modo (`text`, `title_search`, `query`):
`zephyridine`, `blorficator`, `   zephyridine   ` (o `strip` é aplicado).

Por que o item 4 existe — sondagens legado×serviço (registradas nos testes)
mostraram divergência real:

| Classe | Legado (Tantivy) | Serviço | Decisão |
| --- | --- | --- | --- |
| vários termos | exige **todos** (E lógico) | aceita **qualquer** (união por contagem) | fica no legado |
| acentuação (`cafe` × `café`) | dobra para ASCII (`ascii_fold`) | substring crua | fica no legado |
| pontuação (`zephyridine!`) | token por pedaço não-espaço | `\w+` remove a pontuação | fica no legado |
| substring × termo (`mail` × `email`) | casa termo inteiro | casa substring | roteado; quando o serviço erra por completo, `SEARCH_ACL_FALLBACK_ON_EMPTY` devolve ao legado |
| tag em modo `text`/`title` | não busca tags | busca tags | conhecido e documentado (abaixo) |

## Fallback (a UI nunca quebra)

| Situação | Comportamento | Evento |
| --- | --- | --- |
| serviço falha após retries (conexão, 429/5xx, timeout) | `SEARCH_ACL_FALLBACK_ENABLED=true` → índice legado; `false` → erro explícito para a view | `search.routing.fallback_triggered` (`reason=service_error`) |
| serviço responde vazio | `SEARCH_ACL_FALLBACK_ON_EMPTY=true` → índice legado (cobre índice não sincronizado e campos não indexados); `false` → resposta vazia | `search.routing.fallback_triggered` (`reason=empty_result`) |
| resposta fora do contrato / `document_id` não numérico | tratada como falha → mesmo caminho do erro | idem |
| configuração inválida | roteador desligado, legado puro | `search.routing.config_error` |
| flag desligada | legado puro, zero HTTP | — |

Observabilidade: eventos JSON no logger `paperless_search_acl.events`
(`search.acl.attempt_succeeded`, `search.acl.attempt_failed`,
`search.routing.request_routed`, `search.routing.fallback_triggered`,
`search.routing.legacy` (DEBUG — pass-through com `reason`),
`search.routing.config_error`), com `trace_id`, `search_mode`, `latency_ms`,
`http_status` e `error_code`.

## Diagramas

### C4 — contêiner/componente do caminho de busca

```mermaid
flowchart LR
    subgraph monolith["Monólito Paperless-ngx (webserver)"]
        UI["UI Angular / API DRF<br/>GET /api/documents/?text= | ?query= | ?title_search="]
        VS["UnifiedSearchViewSet<br/>intersect_and_order + TantivyRelevanceList"]
        ACL["paperless_search_acl<br/>SearchAclAppConfig.ready() → patch<br/>policy · SearchRouter · client · shaping"]
        ORM["ORM Django<br/>queryset visível (permissões)"]
        IDX[("Índice Tantivy legado<br/>escrituras 100% aqui")]
    end

    SVC["Search Service<br/>GET /api/v1/search/query<br/>Bearer SEARCH_SERVICE_TOKEN"]

    UI --> VS
    VS -->|"search_ids / highlight_hits"| ACL
    ACL -->|"flag off · não roteável · fallback"| IDX
    ACL -->|"flag on · consulta simples"| SVC
    SVC -.->|"IDs crus (sem IAM)"| ACL
    ACL --> VS
    VS --> ORM
    ORM -.->|"IDs visíveis na ordem do motor"| UI
```

### Sequência — roteamento com fallback

```mermaid
sequenceDiagram
    autonumber
    participant UI as UI/API
    participant VS as UnifiedSearchViewSet
    participant BE as TantivyBackend (patch)
    participant R as SearchRouter
    participant S as Search Service
    participant L as Índice Tantivy
    participant O as ORM (permissões)

    UI->>VS: GET /api/documents/?text=zephyridine
    VS->>BE: search_ids(query, user)
    BE->>R: route_search_ids(...)
    alt flag off ou consulta não roteável
        R->>L: método original (sem HTTP)
        L-->>R: IDs (já filtrados por permissão)
    else flag on e consulta simples
        R->>S: GET /api/v1/search/query?q=…&limit=100 (Bearer)
        alt serviço responde com resultados
            S-->>R: IDs em ordem de relevância
            R-->>BE: IDs (+ cache p/ highlight)
        else serviço falha após retries ou responde vazio
            S--xR: 5xx/timeout ou []
            R->>L: fallback (evento fallback_triggered)
            L-->>R: IDs legados
        end
    end
    R-->>VS: list[int]
    VS->>O: intersect_and_order(ids, queryset visível)
    O-->>VS: IDs visíveis na ordem
    VS->>BE: highlight_hits(query, página)
    BE->>R: route_highlight_hits (reutiliza cache)
    R-->>VS: SearchHit {id, score, rank, highlights <b>}
    VS-->>UI: página paginada (TantivyRelevanceList)
```

## Limitações conhecidas (não corrigidas aqui)

1. **Profundidade de página**: o serviço expõe no máximo 100 IDs por consulta
   (`SEARCH_ACL_MAX_RESULTS`); paginação além disso enxerga só o que o serviço
   devolveu. O legado não tinha esse teto.
2. **Ranking**: ordenação do serviço é por contagem de ocorrências; a do
   legado é BM25 normalizado. Com resultados empatados a ordem pode diferir e
   o `score` exibido tem semântica diferente (a UI exibe barra com max=1).
3. **Snippet/highlight**: o fragmento vem da janela de 30/100 caracteres do
   serviço (texto puro escapado + `<b>`), não do fragmento do Tantivy — mesma
   marcação, conteúdo do trecho pode diferir.
4. **Tags nos modos `text`/`title`**: a busca simples do Paperless não olha o
   campo `tag`; o serviço (que indexa tags) pode devolver **mais** documentos
   que o legado para um termo que só existe em tags. A matriz da Issue 4 usa
   `?query=` (que busca tags nos dois lados) para provar equivalência.
5. **`correspondent`/`document_type`**: o backfill envia só
   `title/content/tags`; quando o nome existe só nesses campos, o serviço
   responde vazio e o `SEARCH_ACL_FALLBACK_ON_EMPTY` devolve ao legado (caso
   coberto pela matriz).
6. **Consulta multi-termo e gramática**: ficam no legado até que o serviço
   alinhe semântica (E×OU) e gramática — transição híbrida prevista pela
   Issue 9 ("ou híbrido durante a transição").
7. **Sincronização**: a equivalência assume índices coerentes; a consistência
   incremental é a Issue 10 (backfill único hoje).
8. **`autocomplete` e `more_like_this`**: permanecem 100% legados por não
   terem contrato no serviço.

## Como validar

```bash
./poc/scripts/test-poc.sh
```

- `test_search_acl.py` — política, cliente, roteador, fallback, patch, shaping;
- `test_search_acl_matrix.py` — matriz da Issue 4 (conteúdo, título, tag,
  tipo, correspondente — positivo e negativo —, consulta vazia, caracteres
  especiais, sem resultados, usuário não-superusuário, paginação, highlights,
  queda do serviço), provando **flag off == legado** (oráculo = método
  original) e **flag on == equivalente**.

## Rollback

1. `SEARCH_ACL_ENABLED=false` no `.env`;
2. reiniciar o webserver (`make modernized-up`);
3. o índice Tantivy legado segue sendo a fonte de verdade — nenhuma escrita foi
   alterada pela Issue 9.
