# Sequência planejada da migração de OCR

**Estado:** proposta da Atividade 3; não implementada. O diagrama inclui
shadow, canário, idempotência e rollback futuros. O fluxo realmente validado na
PoC termina no OCR Mock e está documentado na Atividade 2.

```mermaid
sequenceDiagram
    autonumber
    actor U as Usuário/canal de entrada
    participant API as Paperless Web/API
    participant Q as Valkey/Celery
    participant C as ConsumerPlugin
    participant R as ParserRegistry
    participant L as OCR legado
    participant A as Parser ACL
    participant O as Serviço OCR externo
    participant P as PostgreSQL/Mídia
    participant I as Tantivy
    participant Op as Operação

    U->>API: Envia documento
    API->>Q: Publica consume_file
    Q->>C: Entrega tarefa
    C->>R: Seleciona parser por MIME, workflow e flag

    alt ACL desabilitada ou remoto não permitido
        R-->>C: RasterisedDocumentParser
        C->>L: parse(documento)
        L-->>C: texto, páginas e archive
    else ACL habilitada para a coorte
        R-->>C: AclDocumentParser
        C->>A: parse(documento)
        A->>O: POST /v1/ocr + token + request/idempotency key
        alt resposta válida
            O-->>A: texto, páginas, archive e checksums
            A-->>C: resultado traduzido para ParserProtocol
            opt Shadow Mode futuro
                C->>L: executa legado como fonte autoritativa
                L-->>C: resultado legado
                C->>C: compara e descarta resultado externo
            end
        else timeout ou resultado ambíguo
            O--xA: resposta ausente/incompleta
            A--xC: ParseError; sem fallback automático
            C-->>Q: tarefa em falha visível
            Op->>Op: reconciliar pela chave antes de repetir
        else autenticação, contrato ou checksum inválido
            O-->>A: erro ou resposta rejeitada
            A--xC: ParseError categorizado
            Op->>Op: conter rota e corrigir causa
        end
    end

    opt resultado autoritativo válido
        C->>P: persiste conteúdo e arquivos
        C->>I: sinaliza indexação
        I-->>C: documento pesquisável
    end

    opt Rollback operacional
        Op->>R: desabilita ACL para novos consumos
        R-->>C: seleciona OCR legado
        Op->>P: identifica/reprocessa coorte afetada
        Op->>I: confirma reindexação e busca
    end
```

No shadow, a implementação futura deve garantir que somente o resultado legado
alimente persistência e índice. No canário, o resultado externo só será
autoritativo para coortes explícitas e observáveis.

