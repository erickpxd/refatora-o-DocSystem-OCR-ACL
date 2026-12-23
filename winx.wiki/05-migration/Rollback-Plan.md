---
title: "Plano de rollback"
---

| Sintoma | Ação | Confirmação |
| --- | --- | --- |
| Qualidade ou erro de OCR remoto | Defina `OCR_ACL_ENABLED=false` e aplique com `make modernized-up` | Envie uma fixture e confirme que o novo processamento usou OCR local |
| Falha ou divergência de busca | Defina `SEARCH_ACL_ENABLED=false` e aplique com `make modernized-up` | Confirme a busca no legado e a ausência de novas rotas remotas |
| Lote incorreto no Search | Com a leitura remota desligada, valide o manifesto e execute `make search-backfill-rollback` | Compare totais e IDs. Uma projeção já ausente é esperada na repetição. |

A reversão do backfill apaga os IDs projetados no manifesto. Se esses IDs foram sobrescritos sobre um índice preexistente, use o backup para recuperar os valores anteriores. OCR já persistido requer reprocessamento quando o conteúdo estiver incorreto.

[Runbook detalhado](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docs/migration-runbook.md) · [Backup e restauração](/11-operations/Backup-and-Recovery)
