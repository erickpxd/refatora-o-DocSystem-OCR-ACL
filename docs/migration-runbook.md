# Runbook de migração e rollback (monólito → OCR e Search Service)

Guia único para o operador habilitar, validar e **reverter** as duas ACLs do
monólito, na ordem certa e com critérios de passagem explícitos. Complementa
[`search-routing.md`](search-routing.md) (política de roteamento) e
[`observability.md`](observability.md) (logs, métricas e limites de alerta).

**Princípio:** o Paperless e o índice Tantivy continuam sendo a fonte de
verdade durante todo o processo. Nenhuma etapa abaixo grava no índice legado
nem altera documentos; os dois serviços são projeções/processadores
descartáveis. Por isso todo rollback é "desligar a flag e reiniciar".

## Mapa de decisão

```
 0 Pré-condições + backup ──▶ 1 OCR ACL ──▶ 2 Backfill ──▶ 3 Search SOMBRA ──▶ 4 Search CANÁRIO ──▶ 5 Pleno
        │                        │              │               │                    │               │
     (não passa:            R1 volta ao     R2 apaga o      R3 nada a        R4 flag=false     R4 flag=false
      não começa)           Tesseract        manifesto      reverter         + restart         (+ R2 se índice ruim)
```

Cada fase só começa quando a anterior cumpriu seu **portão**. Em dúvida, volte
um passo: todos os rollbacks são seguros de repetir (idempotentes).

> **O que existe no código e o que é procedimento.** O código só tem duas
> chaves **globais**: `OCR_ACL_ENABLED` e `SEARCH_ACL_ENABLED`. Não há
> roteamento por usuário nem por percentual. "Sombra" e "canário" abaixo são
> definidos **operacionalmente** com o que existe: sombra = serviço populado e
> comparado com a flag desligada; canário = flag ligada por janela curta,
> limitada pela política de roteamento (só consultas de um termo ASCII vão ao
> serviço; o resto fica no legado) e sob os limites do `make acl-check`.

## Variáveis e comandos usados

| Item | Valor |
| --- | --- |
| Flags | `OCR_ACL_ENABLED`, `SEARCH_ACL_ENABLED` no `.env` (padrão do `.env.example`: `false`) |
| Observação | `OCR_ACL_ENABLED` tem padrão **`true`** no `docker-compose.modernized.yml` quando ausente do `.env`; sempre declare a flag explicitamente |
| Aplicar mudança de flag | `make modernized-up` (recria o `webserver`; não apaga volumes) |
| Saúde | `make healthcheck` (inclui OCR e Search) |
| Contadores e alerta | `make acl-stats SINCE=15m`, `make acl-check SINCE=15m` (código 1 = limite excedido) |
| Backup | `make backup` ([`scripts/backup.sh`](../scripts/backup.sh)) |
| Backfill | `make search-backfill-dry-run`, `make search-backfill`, `make search-backfill-rollback` |

Limites do `acl-check` (valem com ≥ 10 amostras): fallback do OCR ≤ 10 %,
p95 do OCR ≤ 15 s, falhas de busca ≤ 5 %, p95 de busca ≤ 500 ms.

---

## Fase 0 — Pré-condições e backup

Não avance se qualquer item falhar.

### 0.1 Ambiente

- [ ] Repositórios irmãos `paperless-ocr-service` e `paperless-search-service`
      clonados ao lado deste (o overlay faz `build` a partir deles) e na
      versão a implantar (`git -C ../paperless-ocr-service log -1`).
- [ ] `make config` e `make services-test` passam.
- [ ] Espaço livre em disco ≥ 2× o tamanho de `media` + banco
      (`docker system df -v`, `df -h`).
- [ ] Stack legada saudável: `make up && make healthcheck`.

### 0.2 Tokens e segredos

- [ ] `OCR_SERVICE_TOKEN` e `SEARCH_SERVICE_TOKEN` definidos no `.env`, **não**
      iguais ao `change-me-*` do `.env.example`, e diferentes entre si
      (`grep -E '^(OCR|SEARCH)_SERVICE_TOKEN=' .env`).
- [ ] `PAPERLESS_API_TOKEN` de um usuário técnico (só o backfill usa; gere em
      *Meu perfil → Token de API*). Leitura basta.
- [ ] Flags explícitas no `.env`: `OCR_ACL_ENABLED=false` e
      `SEARCH_ACL_ENABLED=false` (estado inicial), `OCR_ACL_FALLBACK_ENABLED=true`,
      `SEARCH_ACL_FALLBACK_ENABLED=true`, `SEARCH_ACL_FALLBACK_ON_EMPTY=true`.
- [ ] `.env` não versionado (`git check-ignore .env`).

### 0.3 Linha de base

Registre antes de mexer em qualquer coisa (anexe à ata da janela):

```bash
make healthcheck
curl -s -H "Authorization: Token $PAPERLESS_API_TOKEN" \
  'http://localhost:8000/api/documents/?page_size=1' | jq .count   # total de documentos
```

Guarde também 5–10 consultas de um termo que o time sabe que existem e o
resultado atual (`curl .../api/documents/?text=<termo>` → `count` e IDs). Elas
são o oráculo das fases 3 e 4.

### 0.4 Backup (obrigatório antes de qualquer migração que afete índice)

```bash
make backup          # grava backups/<UTC>/ com SHA256SUMS
```

Conteúdo: `paperless.pgdump` (banco), `paperless-media-data.tar.gz` (documentos
e dados do Paperless, **inclui o índice Tantivy**, que fica em `data/`),
`search.db` (índice do Search Service, cópia consistente do SQLite) e o
manifesto do backfill, se existir. Opcionalmente, `make export` gera também o
export portátil do `document_exporter` em `./export`.

- [ ] Os três arquivos existem e `sha256sum -c SHA256SUMS` (dentro da pasta)
      passa.
- [ ] O backup foi copiado para **fora** do host da stack.
- [ ] Anote o caminho do backup na ata; é o ponto de restauração.

Backup é feito **antes da Fase 1** e **de novo antes da Fase 2** (backfill) e
antes de cada ligação da flag de Search (fases 4 e 5) se houve mudança de
dados entre elas.

---

## Fase 1 — Habilitar a ACL de OCR

Afeta documentos **novos** consumidos depois da ligação; documentos já
processados não são reprocessados.

1. Edite `.env`: `OCR_ACL_ENABLED=true` (fallback para o Tesseract segue
   `true`).
2. `make modernized-up` e depois `make healthcheck` (OCR deve aparecer sadio).
3. Envie um lote pequeno e conhecido (3–5 arquivos: PNG, PDF nativo, PDF
   escaneado — os de `./scripts/benchmark-baseline.sh` servem) para `consume/`
   ou pela UI.

### Portão da Fase 1 (valide antes de seguir)

| Verificação | Critério |
| --- | --- |
| Documentos aparecem na UI com texto pesquisável | 100 % do lote |
| `make acl-stats SINCE=15m` | sucesso do OCR = lote; fallback ≤ 10 % |
| `make acl-check SINCE=15m` | código de saída 0 |
| `make trace ID=<trace_id>` de um documento | linha do tempo monólito → OCR completa |
| Nenhum documento do lote em *Tarefas → Falhou* | 0 falhas |

Se `acl-check` tiver < 10 amostras, os limites não valem: processe mais
documentos ou avalie manualmente (fallback do lote = 0).

### R1 — Reverter o OCR

1. `.env`: `OCR_ACL_ENABLED=false`; `make modernized-up`.
2. Novos documentos voltam ao parser legado. Documentos já processados pela
   ACL **permanecem válidos** (o texto já está no banco); se algum estiver
   incorreto, reprocesse-o pela UI (*Ações → Reprocessar*) já com o parser
   legado.
3. Confirme: envie 1 documento e verifique no log que não há eventos `ocr.acl.*`
   novos (`make acl-stats SINCE=5m`).

Fallback automático (`OCR_ACL_FALLBACK_ENABLED=true`) já cobre falhas do
serviço sem intervenção; R1 é para qualidade ruim ou decisão de pausar.

---

## Fase 2 — Backfill do índice do Search Service

Não afeta usuários (a flag de busca continua desligada) mas **escreve no
índice moderno**: faça o backup da seção 0.4 antes.

```bash
make search-backfill-dry-run     # lê tudo, não escreve
make search-backfill             # upserts + manifesto em migration/
```

### Portão da Fase 2

| Verificação | Critério |
| --- | --- |
| Saída do dry-run e do apply | `"failed": 0` e `read == indexed` |
| `read` | = total de documentos da linha de base (0.3) |
| Reconciliação: `GET /api/v1/search/reconcile` (token do Search) | todo ID do Paperless aparece, sem tombstones inesperados |
| `migration/search-backfill-manifest.jsonl` | existe e tem uma linha por documento |

O backfill é idempotente (reexecutar atualiza, não duplica). Novos documentos
**depois** do backfill só entram no Search por um novo backfill — repita-o
imediatamente antes da Fase 4 se houve ingestão (limitação 7 de
[`search-routing.md`](search-routing.md)).

### R2 — Reverter o backfill

```bash
make search-backfill-rollback    # DELETE só dos IDs do manifesto
```

Saída esperada: `"requested": N, "removed": N, "failed": 0`. Repetir é seguro.
Se o manifesto se perdeu: restaure `search.db` do backup (ver "Restaurar um
backup") em vez de apagar às cegas. Como a flag de busca está desligada, o R2
não tem impacto visível ao usuário.

---

## Fase 3 — Search em modo **sombra** (flag desligada)

**Critérios de entrada** (todos):

- [ ] Fase 1 concluída com portão aprovado há ≥ 24 h de uso real (ou lote de
      teste aprovado, em ambiente de teste).
- [ ] Fase 2 concluída; backfill repetido hoje se houve ingestão.
- [ ] Backup recente (0.4) verificado.
- [ ] `make healthcheck` verde, incluindo o Search Service.

Sombra = o serviço responde, mas **ninguém depende dele**. Compare, para cada
consulta da linha de base, o legado (pela UI/API, flag off) com o serviço
direto:

```bash
docker compose --env-file .env -f docker/docker-compose.yml \
  -f docker/docker-compose.modernized.yml exec -T search-service python3 -c "
import os,json,urllib.request as u
r=u.Request('http://localhost:8002/api/v1/search/query?q=TERMO&limit=100',
  headers={'Authorization':'Bearer '+os.environ['SEARCH_SERVICE_TOKEN']})
d=json.load(u.urlopen(r)); print(d['total'],[x['document_id'] for x in d['results']])"
```

### Portão da Fase 3 → 4 (entrada do canário)

| Verificação | Critério |
| --- | --- |
| Consultas de um termo da linha de base | o conjunto de IDs do serviço **contém** o do legado (o serviço pode ter a mais: tags, substring — limitações 4 e 5); nenhum ID do legado ausente |
| Latência do serviço nas consultas acima | p95 ≤ 500 ms |
| Divergências | cada uma explicada pelas limitações de `search-routing.md` e registrada |
| Permissões | o teste de matriz passa (`./poc/scripts/test-poc.sh`); o corte de permissão é do monólito |

Divergência **não explicada** = não entre no canário; corrija ou reverta (R2)
e refaça o backfill.

---

## Fase 4 — Search em **canário**

**Critérios de entrada** (todos): portão da Fase 3 aprovado; janela
combinada com quem usa o ambiente; responsável de plantão com acesso ao `.env`;
backup (0.4) feito **nesta janela**.

A chave é global, então o canário é **curto e observado**:

1. `.env`: `SEARCH_ACL_ENABLED=true`; `make modernized-up`; `make healthcheck`.
2. Execute as consultas da linha de base **pela UI/API** (agora roteadas) e
   uma consulta multi-termo e uma com `tag:` (devem continuar no legado).
3. Observe por **no mínimo 30 min** (ou ≥ 30 buscas roteadas):
   `make acl-stats SINCE=30m` e `make acl-check SINCE=30m`;
   com a camada opcional, o painel do Grafana (`make observability-up`).

### Portão da Fase 4 → 5

| Verificação | Critério |
| --- | --- |
| `make acl-check SINCE=30m` | código de saída 0 |
| Falhas de busca | ≤ 5 %; fallback `empty_result` explicado (índice defasado → refazer backfill) |
| p95 da busca roteada | ≤ 500 ms |
| Resultados das consultas da linha de base | equivalentes aos da Fase 3 |
| Consultas multi-termo / `tag:` | continuam legadas (`search.routing.legacy`, nível DEBUG) |
| Reclamações de usuário | nenhuma de resultado faltando |

**Gatilhos de rollback imediato (R4):** `acl-check` com código 1; resultado
sabidamente faltando; p95 > 500 ms sustentado; qualquer erro 5xx da UI
atribuível à busca.

### R4 — Reverter o roteamento de busca

1. `.env`: `SEARCH_ACL_ENABLED=false`.
2. `make modernized-up` (recria o `webserver`; ~1 min).
3. Confirme: `make acl-stats SINCE=5m` sem novos `search.routing.request_routed`
   e a mesma consulta pela UI retornando o resultado do legado.

Efeito: legado puro, **zero HTTP** ao serviço. Nada foi escrito no Tantivy,
então não há dado a restaurar. O Search Service pode ficar de pé (inofensivo)
ou ser desligado com `docker compose ... stop search-service`.

---

## Fase 5 — Pleno

**Entrada:** portão da Fase 4 aprovado e ≥ 24 h em canário sem gatilho de
rollback (ou aceite explícito do responsável). Em "pleno" a configuração é a
mesma do canário; muda o compromisso: remova a janela de observação curta e
mantenha o `make acl-check` agendado (ex.: cron a cada 15 min) e o rollback R4
disponível. Mantenha `SEARCH_ACL_FALLBACK_ENABLED=true` e
`SEARCH_ACL_FALLBACK_ON_EMPTY=true`.

Rotina contínua: repita o backfill após ingestão relevante (a sincronização
incremental não existe hoje) e faça `make backup` periódico.

---

## Restaurar um backup

Somente se uma restauração for realmente necessária (corrupção, não "flag
desligada"). Pare a escrita antes: `make down`.

```bash
B=backups/<UTC>
( cd $B && sha256sum -c SHA256SUMS )
make up
# Banco (substitui o conteúdo atual):
docker compose --env-file .env -f docker/docker-compose.yml exec -T db sh -c \
  'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists' < $B/paperless.pgdump
# Media e data (inclui o índice Tantivy):
docker compose --env-file .env -f docker/docker-compose.yml exec -T webserver \
  tar -C /usr/src/paperless -xzf - < $B/paperless-media-data.tar.gz
# Índice do Search Service:
docker compose --env-file .env -f docker/docker-compose.yml -f docker/docker-compose.modernized.yml \
  stop search-service
docker run --rm -v capstone-paperless-ngx_searchdata:/data -v "$PWD/$B":/b alpine \
  cp /b/search.db /data/search.db
make modernized-up && make healthcheck
```

(O nome do volume depende do nome do projeto Compose: confira com
`docker volume ls | grep searchdata`.) Teste a restauração em ambiente de
teste **antes** de precisar dela.

---

## Ensaio (drill) de rollback

Critério de aceite: o time executa o rollback em ambiente de teste e anexa
evidência. Procedimento mínimo:

1. Ambiente de teste com a stack modernizada, ≥ 3 documentos e backup feito.
2. Execute as fases 1, 2 e 4 (`SEARCH_ACL_ENABLED=true`) e capture
   `make acl-stats` mostrando buscas roteadas.
3. Execute **R4**, **R2** e **R1** nessa ordem, capturando cada saída.
4. Prove o estado final: `make acl-stats SINCE=5m` sem novos eventos
   `*.acl.*`/`request_routed`, uma busca e um upload funcionando pelo legado,
   `"failed": 0` no R2.
5. Salve o log em `docs/drills/AAAA-MM-DD-rollback.md` (use
   [`docs/drills/TEMPLATE.md`](drills/TEMPLATE.md)) e/ou capturas de tela na
   mesma pasta; referencie o arquivo no cartão da issue.

Registro dos ensaios:

| Data | Ambiente | Executado por | Resultado | Evidência |
| --- | --- | --- | --- | --- |
| _pendente_ | | | | |
