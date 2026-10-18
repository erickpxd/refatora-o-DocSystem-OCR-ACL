# C4 Nível 2 — PoC da ACL de OCR

O diagrama mostra contêineres e módulos relevantes. Na imagem oficial, servidor
web, worker Celery, scheduler e observador da pasta executam no mesmo contêiner
Docker do Paperless-ngx, embora apareçam separados abaixo por responsabilidade.

**Estado do diagrama:** arquitetura implementada e validada na Atividade 2.
Shadow mode, canário, idempotência persistida, TLS/mTLS e OCR real não fazem
parte deste desenho. A evolução futura aparece separadamente em
[`ocr-migration-sequence-planned.md`](ocr-migration-sequence-planned.md).

```mermaid
flowchart LR
    U[Pessoa usuária]

    subgraph PNGX["Sistema Paperless-ngx v3.2.1"]
        WEB["Web/API Django\nUpload e consulta"]
        WORKER["Worker Celery\nConsumerPlugin"]
        REGISTRY["ParserRegistry\nseleção por MIME e score"]
        ACL["AclDocumentParser\npacote externo/ACL"]
        LEGACY["RasterisedDocumentParser\nOCRmyPDF + Tesseract"]
        INDEX["Tantivy\níndice em volume"]
    end

    BROKER["Valkey\nbroker Celery"]
    DB[("PostgreSQL\nmetadados e relações")]
    MEDIA[("Volumes de mídia\noriginal, archive e thumbnail")]
    MOCK["OCR Mock\nFastAPI /v1/ocr"]

    U -->|"HTTPS/HTTP + sessão ou credencial"| WEB
    WEB -->|"publica consume_file"| BROKER
    BROKER -->|"entrega tarefa"| WORKER
    WORKER --> REGISTRY
    REGISTRY -->|"ACL habilitada + remoto permitido\nscore 30"| ACL
    REGISTRY -->|"flag desligada/remoto negado\nscore 10"| LEGACY
    ACL -->|"multipart HTTP v1\nBearer service token"| MOCK
    MOCK -->|"JSON validado\ntexto, páginas e PDF simulado"| ACL
    WORKER --> DB
    WORKER --> MEDIA
    WORKER --> INDEX
    WEB --> DB
    WEB --> INDEX
```

O tráfego entre ACL e Mock permanece na rede interna do Compose. Na PoC local
ele usa HTTP com token; TLS ou mTLS é uma decisão para ambientes posteriores.

## Revisão da Atividade 3

- o diagrama mantém PostgreSQL, mídia e Tantivy sob responsabilidade do
  Paperless-ngx;
- o OCR Mock não acessa banco nem volumes do monolito;
- o parser legado continua disponível como rota alternativa;
- a autenticação mostrada é a da PoC, não a solução proposta para produção.

