# C4 — Nível 2: contêineres

```mermaid
C4Container
    title Contêineres da stack modernizada
    Person(user, "Pessoa usuária")

    System_Boundary(system, "Paperless modernizado") {
        Container(web, "Web/API + UI", "Paperless-ngx/Django", "Fachada, IAM e API Gateway")
        Container(worker, "Worker + ACL", "Celery/Python", "Orquestra consumo e adapta o contrato OCR")
        Container(ocr, "OCR Service", "FastAPI/Tesseract", "OCR real; porta interna 8001")
        Container(search, "Search Service", "FastAPI/SQLite", "Índice persistente; porta interna 8002")
        ContainerDb(db, "PostgreSQL", "PostgreSQL", "Metadados do legado")
        ContainerDb(searchdb, "Índice Search", "SQLite/volume", "Dados pertencentes ao Search Service")
        ContainerQueue(queue, "Broker", "Valkey", "Fila Celery")
        ContainerDb(media, "Mídia", "Volume", "Originais e archives")
    }

    Rel(user, web, "Usa", "HTTP")
    Rel(web, queue, "Publica consume_file")
    Rel(queue, worker, "Entrega tarefa")
    Rel(worker, ocr, "POST /api/v1/ocr/process", "HTTP + Bearer + contrato 1.0")
    Rel(worker, db, "Persiste metadados")
    Rel(worker, media, "Persiste arquivos")
    Rel(web, search, "Fase 2: index/query", "HTTP + Bearer")
    Rel(search, searchdb, "Lê/escreve")
```

OCR e Search não importam código interno um do outro e possuem Dockerfile,
dependências, testes e configuração próprios. O volume do Search pertence
somente a esse serviço.
