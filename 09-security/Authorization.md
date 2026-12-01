---
title: "Autorização"
---

A API do Paperless limita o queryset aos documentos acessíveis à identidade atual. A ACL de busca retorna candidatos e realces para que a view aplique a visibilidade e a paginação. No BFF, a hidratação em lote pelo Paperless usa o token individual e preserva a ordem dos resultados permitidos.

Os escopos do Search controlam operações no índice. Permissões de usuário continuam sob o IAM do Paperless. Teste busca, abertura de documento e fallback com usuários de acessos diferentes.

[Matriz de busca](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/poc/tests/test_search_acl_matrix.py) · [Contrato Search](/04-microservices/Search-Service/API-Reference)
