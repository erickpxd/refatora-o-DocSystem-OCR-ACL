# Preparação para repositórios independentes

## Repositório identificado

- Monorepo atual: `git@gitlab.com:jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx.git`
- Branch de trabalho sincronizada: `develop`

## Unidades preparadas para separação

| Unidade | Diretório | Dependências internas | Repositório individual |
|---|---|---|---|
| OCR Service | `services/ocr-service` | Nenhuma importação de outro serviço | Não fornecido |
| Search Service | `services/search-service` | Nenhuma importação de outro serviço | Não fornecido |
| ACL Paperless | `poc/acl` | Contrato do Paperless v3.2.1 e OCR HTTP v1 | Permanece adaptador do legado |

Cada serviço possui código, requisitos, configuração de exemplo, Dockerfile,
testes e documentação próprios. A orquestração compartilhada fica em `docker/`.
Para a separação definitiva ainda são necessários os links dos repositórios
Git remotos de OCR Service e Search Service. Nenhum remoto foi criado ou
suposto automaticamente.
