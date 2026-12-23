---
title: "ADR 0001 — Parser externo como ACL do OCR"
---

- **Estado:** aceito para a PoC
- **Data:** 18 de outubro de 2026
- **Versão-alvo:** Paperless-ngx v3.2.1, commit `7575d6078227ebdb4cf443f263d53ebc7575aa37`

## Contexto

O `ConsumerPlugin` seleciona parsers por `ParserRegistry`. A versão analisada
descobre implementações externas pelo entry point `paperless_ngx.parsers` e
aceita objetos estruturalmente compatíveis com `ParserProtocol`. Alterar a view
de upload, dividir `consume_file` ou permitir acesso do serviço OCR aos modelos
Django aumentaria acoplamento e superfície de regressão.

## Decisão

Implementar a ACL como pacote Python instalável contendo
`AclDocumentParser`. O pacote é instalado em uma imagem derivada, registra o
entry point oficial e usa score `30` somente quando `OCR_ACL_ENABLED=true`.
Como declara `uses_remote_service=True`, o registry também respeita
`allow_remote` e `PAPERLESS_REMOTE_OCR_MODE`.

O parser traduz `Path`, MIME type, idioma e `produce_archive` para um DTO
independente e envia multipart HTTP ao OCR Mock. A resposta é validada por
schema, `request_id`, checksum, tamanho e status antes de ser convertida para os
métodos do `ParserProtocol`.

Não há retry ou fallback automático depois de timeout/erro ambíguo. A tarefa
falha de forma visível para evitar processamento duplicado. O rollback é feito
desativando a feature flag, o que devolve a seleção ao Tesseract.

## Alternativas consideradas

- alterar `RemoteDocumentParser`: rejeitada por modificar o núcleo e acoplar a
  PoC ao engine Azure;
- condicionar diretamente `ConsumerPlugin`: rejeitada por duplicar a
  responsabilidade do registry;
- criar nova tarefa Celery: rejeitada para a PoC pelo impacto em arquivos
  temporários, idempotência e transações.

## Consequências

### Positivas

- nenhuma alteração no código oficial;
- todos os canais que convergem em `consume_file` podem usar a ACL;
- persistência, sinais e Tantivy continuam no monolito;
- Tesseract permanece disponível e testável como rollback.

### Negativas e riscos

- o pacote executa no processo do worker e acompanha o contrato da versão
  específica do Paperless-ngx;
- a chamada HTTP adiciona latência e possibilidade de indisponibilidade;
- o token estático em variável de ambiente é adequado apenas à PoC local;
- a resposta com PDF em Base64 não é indicada para documentos grandes.

## Critérios de revisão

A Atividade 3 manteve a decisão e registrou ADRs complementares. Revisar este
ADR antes da implementação do OCR real ou se houver mudança de versão do
Paperless-ngx, job assíncrono, streaming, mTLS ou alteração do contrato
`ParserProtocol`.

