# OCR Service

Microsserviço FastAPI/Tesseract independente. Aceita PDF, PNG, JPEG e TIFF em
`POST /api/v1/ocr/process`, exige Bearer token e contrato `1.0` e retorna texto,
metadados, checksums e, quando solicitado, PDF pesquisável.

- Swagger UI: `/docs`
- OpenAPI: `/openapi.json`
- Saúde: `/api/v1/ocr/health`
- Imagem: construída pelo `Dockerfile` deste diretório

Na stack completa, execute `make modernized-up`. Configuração local está em
`.env.example`; nenhum segredo deve ser versionado.
