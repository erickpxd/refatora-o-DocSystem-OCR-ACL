# Sequência atual do processamento OCR

Visão técnica dos componentes e chamadas internas. Para o modelo funcional
resumido usado nos testes, consulte [`ocr-flow.md`](ocr-flow.md).

Diagrama baseado no código do Paperless-ngx `v3.2.1`, commit
`7575d6078227ebdb4cf443f263d53ebc7575aa37`.

```mermaid
sequenceDiagram
    autonumber
    actor U as Usuário
    participant API as Django API / PostDocumentView
    participant FS as Scratch / Media filesystem
    participant B as Broker Redis-compatible
    participant W as Celery worker / consume_file
    participant C as ConsumerPlugin
    participant R as ParserRegistry
    participant O as Parser escolhido
    participant DB as PostgreSQL
    participant S as Django signals
    participant I as Índice Tantivy

    U->>API: POST /api/documents/post_document/ (multipart)
    API->>FS: grava arquivo temporário
    API->>B: consume_file.apply_async(input_doc, overrides)
    API-->>U: task_id
    B->>W: entrega tarefa
    W->>C: executa cadeia de plugins
    C->>FS: cria working copy e detecta MIME
    C->>R: get_parser_for_file(..., allow_remote)
    R-->>C: classe do parser com maior score
    C->>O: configure(ParserContext)
    C->>O: parse(path, mime_type, produce_archive)
    alt OCR local
        O->>O: OCRmyPDF / Tesseract
    else OCR remoto configurado
        O->>O: chamada HTTPS e polling do engine
    end
    O-->>C: texto, data, archive_path e page_count
    C->>O: get_thumbnail(...)
    C->>DB: cria Document e relacionamentos
    C->>S: document_consumption_finished
    S->>I: add_or_update(document)
    C->>FS: grava original, thumbnail e archive
    C->>DB: salva nomes e checksums finais
    C-->>W: document_id
```

## Variações de entrada

- A pasta observada por `document_consumer` substitui as três primeiras etapas
  do upload HTTP e publica a mesma tarefa Celery.
- A ingestão por e-mail cria um arquivo temporário e uma signature da mesma
  tarefa `consume_file`.
- O reprocessamento chama o registry novamente e pode solicitar OCR remoto.

## Limite recomendado para a ACL

```mermaid
flowchart LR
    C[ConsumerPlugin] --> R[ParserRegistry]
    R -->|legado / fallback| L[RasterisedDocumentParser]
    R -->|feature flag / workflow| A[Parser ACL externo]
    A -->|HTTP + contrato versionado| M[Microsserviço OCR]
```

O segundo diagrama é uma proposta, não uma implementação existente.

