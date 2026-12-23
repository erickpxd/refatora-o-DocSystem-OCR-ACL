---
title: "Fluxos críticos"
---

1. **Autenticação:** o Paperless valida a identidade e determina a visibilidade do acervo.
2. **Upload:** a API aceita o arquivo, entrega a tarefa ao Celery e retorna um identificador de processamento.
3. **OCR e persistência:** o worker seleciona um parser, extrai texto e persiste o registro e os arquivos.
4. **Indexação e consulta:** o legado atualiza o Tantivy e entrega resultados conforme permissões e paginação.

[Fluxos do Laboratório 3](/15-laboratories/Laboratory-03/flows) · [Sequências da integração atual](/03-architecture/Sequence-Diagrams)
