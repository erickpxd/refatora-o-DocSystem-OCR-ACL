---
title: "Testes ponta a ponta"
---

| Cenário | Alvo no capstone |
| --- | --- |
| Upload, OCR, persistência e busca no legado e no modernizado | `make upload-search-e2e` |
| Fluxo pela interface web em ambiente Docker isolado | `make browser-e2e` |
| Fluxos do protótipo de toggles e rollback | `make prototype-test` |

Use uma fixture sintética e verifique ID da tarefa, presença do texto, resultado da consulta e comportamento após desativar a ACL. Guarde relatórios ou capturas com o ambiente da execução.

[Guia E2E upload e busca](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docs/e2e-upload-search.md) · [Guia do Laboratório 8](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/COMO_RODAR_LAB8.md)
