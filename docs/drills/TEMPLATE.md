# Ensaio de rollback — AAAA-MM-DD

- **Ambiente:** (host, commit do monólito, commits dos repositórios irmãos)
- **Executado por:** (nomes)
- **Backup usado:** `backups/<UTC>` (`sha256sum -c` ok: sim/não)

## Estado inicial
`make healthcheck`, total de documentos, flags do `.env` (sem tokens).

## Habilitação (fases 1, 2, 4)
Saídas de `make acl-stats`, `make search-backfill` (`failed`) e `make acl-check`.

## Rollback
| Passo | Comando | Saída (trecho) | OK |
| --- | --- | --- | --- |
| R4 | `SEARCH_ACL_ENABLED=false` + `make modernized-up` | | |
| R2 | `make search-backfill-rollback` | | |
| R1 | `OCR_ACL_ENABLED=false` + `make modernized-up` | | |

## Estado final
Busca e upload pelo legado; `make acl-stats SINCE=5m` sem eventos novos.

## Desvios e ações
(o que não saiu como o runbook previa e o que foi corrigido no runbook)
