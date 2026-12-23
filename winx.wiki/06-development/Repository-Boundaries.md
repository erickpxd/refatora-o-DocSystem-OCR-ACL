---
title: "Repositórios independentes"
---

## Repositórios

- Integração, legado e ACL: `git@gitlab.com:jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx.git`
- OCR Service: `git@gitlab.com:jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service.git`
- Search Service: `git@gitlab.com:jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service.git`

## Limites e dependências

| Unidade | Diretório | Dependências internas | Repositório individual |
|---|---|---|---|
| OCR Service | `paperless-ocr-service` | Nenhuma importação de outro serviço | Independente |
| Search Service | `paperless-search-service` | Nenhuma importação de outro serviço | Independente |
| ACL Paperless | `capstone-paperless-ngx/poc/acl` | Contrato Paperless v3.2.1 e OCR HTTP v1 | Adaptador do legado |

Cada serviço possui código, requisitos, configuração de exemplo, Dockerfile,
testes, documentação e histórico Git próprios. A orquestração compartilhada
fica em `capstone-paperless-ngx/docker` e referencia os clones irmãos apenas
por contrato de build, sem imports de implementação.
