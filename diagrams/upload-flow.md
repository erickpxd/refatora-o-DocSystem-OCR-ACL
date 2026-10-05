# Fluxo de upload

```mermaid
flowchart TD
    A[Usuário] --> B[Login]
    B --> C[Upload]
    C --> D[Processamento]
    D --> E[OCR]
    E --> F[Indexação]
    F --> G[Documento disponível]
```

O diagrama representa a visão funcional usada no laboratório; etapas internas podem variar conforme o arquivo e a configuração.

