# Cenários de consistência eventual

| Cenário | Elasticsearch | PostgreSQL + pgvector |
|---|---|---|
| Atraso de visibilidade após escrita (ms) | 489.1 | 2.6 |
| v3 → v2 atrasado → v3 duplicado (aplicados/descartados) | {'applied': 0, 'stale': 2} | {'applied': 0, 'stale': 2} |
| Título final | Conta de energia elétrica - outubro/2024 (v3) | Conta de energia elétrica - outubro/2024 (v3) |
| Delete v4 + update v3 atrasado → doc visível? | False | False |
| Reconciliação 1ª passada | {'missing': [81], 'outdated': [6], 'orphans': [2, 1000]} | {'missing': [81], 'outdated': [6], 'orphans': [2, 1000]} |
| Reconciliação 2ª passada (convergência) | {'missing': [], 'outdated': [], 'orphans': []} | {'missing': [], 'outdated': [], 'orphans': []} |
| Doc 81 restaurado / Doc 6 atualizado | True / Contrato de trabalho - Analista de Dados (editado no monólito) | True / Contrato de trabalho - Analista de Dados (editado no monólito) |
