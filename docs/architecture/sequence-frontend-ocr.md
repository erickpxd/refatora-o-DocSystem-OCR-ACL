# Sequência — frontend, gateway, OCR e legado

```mermaid
sequenceDiagram
    autonumber
    actor U as Pessoa usuária
    participant UI as SPA Paperless
    participant GW as Web/API Paperless (Gateway)
    participant Q as Celery/Valkey
    participant ACL as Worker + ACL
    participant OCR as OCR Service
    participant DB as PostgreSQL/Mídia

    U->>UI: Seleciona documento
    UI->>GW: POST /api/documents/post_document/
    GW->>Q: Publica consume_file
    GW-->>UI: task_id aceito
    Q->>ACL: Entrega tarefa
    ACL->>OCR: POST /api/v1/ocr/process<br/>Bearer + X-Contract-Version + X-Request-ID
    OCR->>OCR: Tesseract/PDF processing
    OCR-->>ACL: texto, páginas, checksum e archive
    ACL->>ACL: Valida e traduz para ParserProtocol
    ACL->>DB: Persiste conteúdo e artefatos
    UI->>GW: Consulta status/documento
    GW-->>UI: Documento e conteúdo OCR
    U->>UI: Pesquisa termo reconhecido
    UI->>GW: GET /api/documents/?query=...
    GW-->>UI: Resultado indexado pelo legado
```

Essa é a integração inicial com o frontend: a SPA existente não chama o OCR
diretamente. Ela usa o Gateway/legado, acompanha a tarefa e exibe o conteúdo
persistido após a ACL obter o resultado do microsserviço. O roteamento das
consultas para o Search Service é uma etapa da fase 2 e não é apresentado como
concluído.
