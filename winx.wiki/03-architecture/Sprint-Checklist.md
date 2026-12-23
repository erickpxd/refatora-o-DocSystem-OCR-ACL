---
title: "Auditoria do checklist da sprint"
---

Auditoria feita sobre `develop` após sincronização com `origin/develop`.

| Item | Estado | Evidência ou limitação |
|---|---|---|
| Análise do legado | Concluído | Wiki `legacy-analysis`, fluxos e stack Compose |
| Execução em Docker Compose | Concluído | `docker/docker-compose.yml` e scripts operacionais |
| Monólito vs. microsserviços | Concluído | Documentação do laboratório 4 e C4 deste diretório |
| 12 Factor App | Concluído | [Relatório do Laboratório 4](/15-laboratories/Laboratory-04/Relatorio) |
| PoC do ACL organizada | Concluído | Pacote isolado em `poc/acl`, contrato e testes em `poc/tests` |
| REST vs. mensageria | Concluído | Decisão em `README.md` neste diretório |
| Orquestração vs. coreografia | Concluído | Decisão em `README.md` neste diretório |
| C4 Context/Container | Concluído | `c4-context.md` e `c4-container.md` |
| Diagrama de sequência | Concluído | `sequence-frontend-ocr.md` |
| Endpoint OCR + Docker | Concluído | Repositório `paperless-ocr-service` e Compose modernizado |
| OpenAPI/Swagger | Concluído | `/openapi.json`, `/docs` e testes de contrato dos serviços |
| Integração inicial com frontend | Concluído para OCR | SPA → Paperless → Celery/ACL → OCR; Search ainda não roteado |
| Tag da entrega parcial | Concluído | Tag anotada local `v0.2.0-sprint-parcial`; nenhum push realizado |

## Pendência fora do recorte desta sprint

O repositório `paperless-search-service` possui persistência e autenticação
próprias, mas a UI do
Paperless ainda consulta o índice legado. Concluir a fase 2 exige um ACL/gateway
de Search, sincronização inicial e estratégia de consistência/rollback; não se
deve afirmar que todas as buscas já passam pelo novo serviço.
