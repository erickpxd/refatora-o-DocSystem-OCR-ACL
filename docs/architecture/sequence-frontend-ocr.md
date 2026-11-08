# Sequência — frontend, gateway, OCR e legado

```mermaid
sequenceDiagram
    autonumber

    actor U as Usuário
    participant UI as Frontend Paperless
    participant API as API Gateway / Paperless
    participant Q as Celery / Valkey
    participant W as Worker Paperless
    participant ACL as Anti-Corruption Layer
    participant OCR as OCR Service
    participant LEG as OCR Legado
    participant DB as PostgreSQL / Mídia
    participant IDX as Índice de Busca

    U->>UI: Seleciona e envia documento
    UI->>API: POST /api/documents/post_document/
    API->>API: Valida usuário e permissões
    API->>Q: Publica tarefa consume_file
    API-->>UI: Upload aceito + task_id

    Q->>W: Entrega tarefa de processamento

    alt ACL habilitada
        W->>ACL: Processa documento com parser externo
        ACL->>ACL: Converte dados para o contrato OCR v1
        ACL->>OCR: POST /api/v1/ocr/process
        Note over ACL,OCR: Bearer Token<br/>X-Contract-Version: 1.0<br/>X-Request-ID

        OCR->>OCR: Valida token, contrato e arquivo
        OCR->>OCR: Executa Tesseract
        OCR->>OCR: Calcula texto, confiança e checksum
        OCR-->>ACL: Texto + metadados + archive

        ACL->>ACL: Valida schema, request ID e checksums
        ACL-->>W: Resultado traduzido para ParserProtocol
    else ACL desabilitada
        W->>LEG: Executa parser OCR original
        LEG-->>W: Texto e arquivo pesquisável
    end

    W->>DB: Persiste documento, texto e metadados
    W->>IDX: Solicita indexação do conteúdo
    IDX-->>W: Documento indexado
    W-->>Q: Processamento concluído

    loop Consulta de status
        UI->>API: GET documento / status da tarefa
        API->>DB: Consulta documento
        DB-->>API: Estado e conteúdo
        API-->>UI: Documento processado
    end

    UI-->>U: Exibe texto reconhecido

    U->>UI: Pesquisa termo do documento
    UI->>API: GET /api/documents/?query=termo
    API->>IDX: Consulta conteúdo indexado
    IDX-->>API: Resultados encontrados
    API-->>UI: Lista de documentos
    UI-->>U: Exibe resultado da busca
```

Essa é a integração inicial com o frontend: a SPA existente não chama o OCR
diretamente. Ela usa o Gateway/legado, acompanha a tarefa e exibe o conteúdo
persistido após a ACL obter o resultado do microsserviço. O roteamento das
consultas para o Search Service é uma etapa da fase 2 e não é apresentado como
concluído.

Com a feature flag da ACL desabilitada, o registry do worker seleciona o parser
OCR original. Isso permite rollback operacional sem alterar o frontend ou o
contrato público do Paperless.
