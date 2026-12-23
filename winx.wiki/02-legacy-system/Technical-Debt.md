---
title: "Dívida técnica"
---

| Ponto | Impacto | Próxima verificação |
| --- | --- | --- |
| Pipeline legado compartilha parser, worker e persistência | Mudanças na ingestão exigem teste integrado | Regressão de upload e fallback com fixtures |
| Motores Tantivy e Search diferem em sintaxe, ranking e paginação | Só o subconjunto definido pela política pode ser roteado | Matriz de paridade com perfis distintos |
| Search depende da atualização da projeção | Índice pode ficar defasado entre execuções do backfill | Validar produtor de eventos e reconciliação ponta a ponta |
| Flags globais das ACLs | Limita a segmentação do piloto | Verificar critérios de sombra e canário antes da habilitação |

[Riscos](/13-project-management/Risks) · [Divergências da busca](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docs/search-routing.md)
