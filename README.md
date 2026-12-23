# DocSystem — OCR, busca e ACL

Capstone de modernização incremental do Paperless-ngx. A interface e a API
continuam responsáveis pelos documentos e pelas permissões. Duas camadas
anticorrupção (ACLs) adaptam as chamadas do sistema legado aos microsserviços
de OCR e busca.

## Arquitetura

```mermaid
flowchart LR
    U["Usuário"] --> P["Interface e API do Paperless-ngx"]
    P --> A["ACL de OCR"] --> O["Serviço de OCR"]
    P --> B["ACL de busca"] --> S["Serviço de busca"]
```

O OCR extrai texto e pode devolver um PDF pesquisável. O serviço de busca
mantém um índice próprio, preenchido a partir dos documentos do Paperless.
O roteamento da busca para o microsserviço é controlado por uma flag e
mantém o índice legado como fallback.

## O que tem neste repositório

| Componente | O que você encontra |
| --- | --- |
| [Capstone](capstone-paperless-ngx/README.md) | Orquestração com Docker Compose, ACLs, testes de integração e migração do índice. |
| [Serviço de OCR](paperless-ocr-service/README.md) | API em FastAPI e Tesseract para processar documentos. |
| [Serviço de busca](paperless-search-service/README.md) | API de indexação e consulta com persistência própria. |
| [Wiki](wiki/home.md) | Arquitetura, decisões, laboratórios e evidências. |

## Executar o laboratório

Com Docker Engine, Docker Compose v2 e Make instalados, execute a partir da
raiz do repositório.

```bash
cd capstone-paperless-ngx
make setup
make modernized-up
make healthcheck
make createsuperuser
```

Abra [localhost:8000](http://localhost:8000) para acessar a interface. O [guia
do Capstone](capstone-paperless-ngx/README.md) detalha a configuração, os
testes e os comandos para interromper o ambiente.

## Documentação e upstream

- [Diagrama C4 de contêineres](wiki/03-architecture/C4-Container.md)
- [Roteamento da busca](capstone-paperless-ngx/docs/search-routing.md)
- [Catálogo dos laboratórios](wiki/15-laboratories/Catalogo.md)
- [Repositório oficial do Paperless-ngx](https://github.com/paperless-ngx/paperless-ngx)
- [Documentação oficial do Paperless-ngx](https://docs.paperless-ngx.com/)
