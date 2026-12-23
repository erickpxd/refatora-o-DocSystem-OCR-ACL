---
title: "Antes e depois"
---

| Eixo | Antes | Depois |
| --- | --- | --- |
| OCR | Parser local no worker | Serviço HTTP chamado pela ACL, com caminho local disponível |
| Busca | Consultas e atualizações no Tantivy | Tantivy segue operacional. Consultas elegíveis podem usar SQLite FTS5. |
| Dados | Estado do acervo no Paperless | O Paperless mantém o acervo e o Search guarda projeções |
| Operação | Verificações da stack legada | Saúde dos serviços, logs correlacionados, métricas e rollback por flag |

No benchmark interno do Search, com 5.000 documentos sintéticos, a mediana agregada registrada foi de 55,17 ms antes e 27,32 ms com FTS5. A comparação é entre versões do **Search Service**. A comparação do OCR com o motor legado tem corpus e metodologia próprios.

[Benchmark de busca](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/docs/search-latency.md) · [Benchmark de OCR](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/docs/BENCHMARK.md)
