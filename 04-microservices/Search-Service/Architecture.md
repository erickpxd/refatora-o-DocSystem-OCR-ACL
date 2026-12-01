---
title: "Arquitetura do Search Service"
---

| Camada | Código | Responsabilidade |
| --- | --- | --- |
| Interface | `interfaces/routes.py` | API HTTP, validação e autenticação |
| Aplicação | `application/use_cases.py` | Operações de consulta e atualização da projeção |
| Domínio | `domain/` | Modelos, versões e realces |
| Infraestrutura | `infrastructure/` | Repositório SQLite/FTS5 e migrações de esquema |

O volume `searchdata` mantém o banco. O serviço aceita snapshots por lote ou eventos versionados. O contrato de reconciliação permite listar IDs, versões e tombstones conhecidos.

[Código](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/src/search_service/main.py) · [Modelo de dados](/03-architecture/Data-Architecture)
