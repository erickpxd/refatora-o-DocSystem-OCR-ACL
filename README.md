# OCR Service

Microsserviço FastAPI/Tesseract independente. Aceita PDF, PNG, JPEG e TIFF em
`POST /api/v1/ocr/process`, exige Bearer token e contrato `1.0` e retorna texto,
metadados, checksums e, quando solicitado, PDF pesquisável.

- Swagger UI: `/docs`
- OpenAPI: `/openapi.json` (static copy: [`openapi.yaml`](openapi.yaml))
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

## API contract (OpenAPI)

The FastAPI app is the **single source of truth** for the OCR contract. Routes,
Pydantic models and `src/ocr_service/openapi.py` define `/openapi.json`, and
[`openapi.yaml`](openapi.yaml) is that same document rendered as a file. Never
edit the YAML by hand.

```bash
make openapi          # regenerate openapi.yaml from the app
make openapi-check    # fail if the committed file is stale
```

The spec documents what the service really does:

- both paths, `POST /api/v1/ocr/process` (production) and `POST /v1/ocr` (the
  OCR Mock's path), and both health endpoints, `/health` and `/api/v1/ocr/health`;
- the optional `OcrResult.metadata` extension (absent from the Mock's answers);
- every error code per status (`400`, `401`, `413`, `415`, `422`, `500
  engine_error`, `503`) as `application/problem+json`;
- the default limits: 15 MiB per upload (`OCR_SERVICE_MAX_UPLOAD_BYTES`) and 50
  PDF pages (`OCR_SERVICE_MAX_PAGES`; a PDF above it fails as `500 engine_error`);
- `servers` for the real service (`http://ocr-service:8001`), the Mock
  (`http://ocr-mock:8001`), local runs and a relative `/`.

`tests/test_openapi_contract.py` runs with `make test` (and therefore in CI):

- it **fails when `/openapi.json` drifts from `openapi.yaml`**, so a route,
  status, limit or schema cannot change without the file following;
- pinned literals notice a limit weakened or an error code dropped, which a
  blind `make openapi` would otherwise hide;
- real answers (success, health and every error code) are validated against the
  committed schemas with `jsonschema`.

The `capstone-paperless-ngx` repository vendors a copy at
`poc/contract/openapi.yaml`; its own test fails when that copy differs from this
file or when the OCR Mock stops fitting it. After changing the contract here,
run `make openapi`, commit the file and copy it there.

## Laboratório 7 — contratos HTTP

A atividade em grupo valida respostas positivas e negativas do OCR, incluindo
erro 500 controlado, autenticação e compatibilidade de contrato. Os testes usam
Pydantic para verificar `OcrResult` e `ErrorEnvelope`; execute `make test` para
rodar a suíte na mesma imagem Python 3.12 do serviço.
