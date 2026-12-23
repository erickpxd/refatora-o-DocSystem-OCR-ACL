---
title: "Migração de dados"
---

O Paperless continua como fonte de verdade para IDs, metadados, documentos e permissões. A migração alimenta o índice moderno com uma projeção derivada. O backfill lê documentos e resolve tags pela API, mantendo o ID original para upsert e reconciliação.

O índice moderno usa contrato de dados próprio. A autorização de entrega ao usuário continua no Paperless. Registre contagens, IDs ausentes e divergências antes de enviar consultas ao novo índice.

[Mapeamento dos campos](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/docs/backfill-mapping.md) · [Estratégia de backfill](/05-migration/Backfill-Strategy)
