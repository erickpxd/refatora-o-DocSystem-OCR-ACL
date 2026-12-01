---
title: 00 - Home e visão geral
---
# Home e visão geral

**Winx · Paperless Migration Capstone · SD6**

O projeto moderniza incrementalmente o OCR e a busca do Paperless-ngx v3.2.1. A interface e a API do Paperless continuam responsáveis pela gestão de documentos e pelo controle de acesso. OCR e Search têm repositórios, contratos e contêineres próprios.

O worker aciona o OCR remoto por uma ACL. Na busca, outra ACL encaminha consultas simples quando habilitada, e o backfill preenche o índice moderno. O legado continua sendo a referência operacional durante a transição.

[Objetivos](/home/Objectives) · [Escopo](/home/Scope) · [Partes interessadas](/home/Stakeholders) · [Glossário](/home/Glossary)

## Acesso rápido

| Executar o projeto | Entender a arquitetura | Consultar evidências |
|--------------------|------------------------|----------------------|
| [Primeiros passos](/06-development/Getting-Started) | [C4 de contêineres](/03-architecture/C4-Container) | [Catálogo dos laboratórios](/15-laboratories/Catalogo) |

## Sumário da wiki

### Sistema e desenvolvimento

Entenda o legado, acompanhe a extração e prepare o ambiente.

- [01 - Sistema legado](/02-legacy-system)
- [02 - Arquitetura](/03-architecture)
- [03 - Microsserviços](/04-microservices)
- [04 - Migração](/05-migration)
- [05 - Desenvolvimento](/06-development)

### Infraestrutura e operação

Configure o ambiente e consulte testes, segurança e telemetria.

- [06 - Infraestrutura](/07-infrastructure)
- [07 - Qualidade](/08-quality-assurance)
- [08 - Segurança](/09-security)
- [09 - Observabilidade](/10-observability)
- [10 - Operação](/11-operations)

### Projeto e entregas

Acompanhe decisões, trabalho da equipe, atividades e resultados.

- [11 - Decisões](/12-decisions)
- [12 - Gestão do projeto](/13-project-management)
- [13 - Inteligência artificial](/14-artificial-intelligence)
- [14 - Laboratórios](/15-laboratories)
- [15 - Resultados](/16-results)

---

[Repositórios e referências](/06-development/Repository-Structure)