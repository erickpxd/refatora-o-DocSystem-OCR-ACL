---
title: "Riscos"
---

| Risco | Sinal | Resposta |
| --- | --- | --- |
| Projeção defasada | IDs esperados ausentes ou fallbacks por resultado vazio | Reconciliar e atualizar antes de ampliar tráfego |
| Diferença de semântica da busca | Divergência de filtros, ordem, realce ou paginação | Limitar consultas elegíveis e comparar com Tantivy |
| Pressão de CPU ou timeout no OCR | p95 e fallback aumentam | Medir carga e usar o caminho legado se necessário |
| Erro de IAM | Usuário recebe resultados fora de sua visibilidade | Interromper habilitação e testar a fronteira do Paperless |
| Rollback sobre projeções preexistentes | IDs compartilhados com lote anterior | Verificar manifesto e manter backup recuperável |

[Limites operacionais](/05-migration/Migration-Validation) · [Dívida técnica](/02-legacy-system/Technical-Debt)
