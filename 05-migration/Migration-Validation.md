---
title: "Validação da migração"
---

| Verificação | Aceite |
| --- | --- |
| OCR | Arquivos do lote aparecem na UI, com texto reconhecido e tarefas concluídas |
| Projeção | Zero falhas, contagens coerentes, manifesto disponível e amostras reconciliadas |
| Permissões | Usuário autorizado vê o documento e outro usuário sem acesso não o recebe |
| Busca | IDs esperados presentes, divergências de ranking explicadas e consultas complexas cobertas no legado |
| Reversão | Nova ingestão e consulta passam pelo caminho legado após desativar as flags |

O runbook usa limites de 10% de fallback e p95 de 15 s para OCR, e 5% de falhas e p95 de 500 ms para busca. O `acl-check` aplica seus limites quando há amostras suficientes na janela.

[Runbook](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docs/migration-runbook.md) · [Catálogo de evidências](/08-quality-assurance/Test-Evidence)
