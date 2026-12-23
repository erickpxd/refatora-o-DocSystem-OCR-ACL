---
title: "Backup e recuperação"
---

`make backup` produz uma pasta `backups/<UTC>/` com dump PostgreSQL, tar de mídia e dados, cópia consistente do SQLite quando disponível e manifesto quando existente. Verifique `SHA256SUMS` e guarde uma cópia fora do host. `make export` gera o formato portátil do Paperless.

Para restaurar, use um ambiente isolado, mantenha a escrita suspensa, confirme o nome dos volumes e restaure a partir do ponto escolhido. Valide saúde, contagens, leitura de mídia e consultas antes de reabrir tráfego. O índice Search também pode ser reconstruído do Paperless.

[Script de backup](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/scripts/backup.sh) · [Procedimento de recuperação](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docs/migration-runbook.md#restaurar-um-backup)
