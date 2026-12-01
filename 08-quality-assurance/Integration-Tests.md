---
title: "Testes de integração"
---

Execute `make poc-test` para validar o parser e o Mock pelo fluxo da PoC. Na stack modernizada, use `make services-test` e `HEALTHCHECK_REQUIRE_MODERNIZED=1 make healthcheck`. A matriz da ACL de busca compara o caminho roteado e Tantivy, incluindo visibilidade e fallback.

Preserve como evidência o cenário, configuração de flags, versão, código de saída e log sanitizado.

[Laboratório 7](/15-laboratories/Laboratory-07) · [Matriz de busca](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/poc/tests/test_search_acl_matrix.py)
