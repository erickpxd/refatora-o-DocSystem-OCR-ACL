# OCR Service

Microsserviço FastAPI/Tesseract independente. Aceita PDF, PNG, JPEG e TIFF em
`POST /api/v1/ocr/process`, exige Bearer token e contrato `1.0` e retorna texto,
metadados, checksums e, quando solicitado, PDF pesquisável.

- Swagger UI: `/docs`
- OpenAPI: `/openapi.json`
- Saúde: `/api/v1/ocr/health`
- Imagem: construída pelo `Dockerfile` deste diretório

## Execução independente

```bash
docker build -t paperless-ocr-service:local .
docker run --rm -p 8001:8001 \
  -e OCR_SERVICE_TOKEN=change-me-local \
  paperless-ocr-service:local
```

Execute `make test` para construir o runtime e rodar a suíte no Python 3.12.
A configuração local está em `.env.example`; nenhum segredo deve ser
versionado.

Repositório: `paperless-ocr-service`. A orquestração com Paperless/ACL fica no
repositório `capstone-paperless-ngx`.

## Laboratório 7 — contratos HTTP

A atividade em grupo valida respostas positivas e negativas do OCR, incluindo
erro 500 controlado, autenticação e compatibilidade de contrato. Os testes usam
Pydantic para verificar `OcrResult` e `ErrorEnvelope`; execute `make test` para
rodar a suíte na mesma imagem Python 3.12 do serviço.
