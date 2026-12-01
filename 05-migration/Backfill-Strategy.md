---
title: "Estratégia de backfill"
---

Na raiz do capstone, configure `PAPERLESS_API_TOKEN` de leitura e as credenciais do Search. Com o ambiente saudável e a flag de busca desligada:

1. Execute `make search-backfill-dry-run`. Registre itens lidos, projetáveis e falhas. O dry-run não grava no Search.
2. Faça backup. Execute `make search-backfill` para aplicar upserts.
3. Guarde `migration/search-backfill-manifest.jsonl`, compare contagens e amostre os IDs. O script acrescenta linhas ao manifesto existente. Arquive e retire o manifesto anterior desse caminho se quiser isolar o próximo lote.

A chave `document_id` evita duplicação. Uma repetição atualiza a projeção. Para remover projeções do lote, use o manifesto da execução correspondente.

[Script do backfill](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/scripts/search_backfill.py) · [Evidências do Laboratório 7](/15-laboratories/Laboratory-07/Evidencias)
