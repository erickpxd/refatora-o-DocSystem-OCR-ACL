---
title: "Arquitetura do legado"
---

O serviço Compose `webserver` executa o Paperless, incluindo a API e os processos de trabalho. PostgreSQL mantém o estado relacional e Valkey funciona como broker. `data` contém o índice Tantivy, e `media` guarda originais e arquivos de arquivo. A seleção de parser se concentra em `ParserRegistry` e segue `ParserProtocol`.

[Diagrama AS-IS](/03-architecture/AS-IS-Architecture) · [Inventário técnico](/15-laboratories/Laboratory-03/atividade-1/inventario-integracoes)
