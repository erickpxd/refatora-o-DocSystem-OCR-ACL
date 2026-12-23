# BFF do Paperless

A API compõe busca e metadados, consulta detalhes e encaminha uploads ao
Paperless para processamento assíncrono pelo worker e pela ACL de OCR.
A interface web do Paperless continua disponível pela porta original.
O contrato versionado em [openapi.yaml](openapi.yaml) é servido em
`/openapi.yaml`.

## Execução local

1. Configure a stack base com `make setup`. Em `.env`, defina
   `SEARCH_SERVICE_READ_TOKEN` com um segredo novo, distinto do token compartilhado.
   Ative `OCR_ACL_ENABLED=true` para usar o OCR remoto.
2. Crie `bff-local/identity.json` com as chaves **públicas** do provedor e os
   tokens individuais do Paperless. O diretório é ignorado pelo Git e montado
   somente para leitura. Conceda acesso à identidade UID 10001 usada pelo
   contêiner. Reserve um usuário com permissão de leitura local para as sondas
   e coloque seu mapeamento primeiro no arquivo.

   ```json
   {
     "issuer": "https://id.exemplo.edu/",
     "audience": "paperless-bff",
     "jwks": {"keys": []},
     "paperless_tokens": {"sub-do-usuario": "token-django-do-usuario"}
   }
   ```

   Preencha `keys` com as chaves RSA do JWKS do provedor, cada uma com
   um `kid` distinto. O exemplo precisa dessas chaves para iniciar.
3. Execute `make bff-up`. Confira `http://127.0.0.1:8003/readyz`. Envie um
   access token RS256 no cabeçalho Bearer das rotas de negócio. Configure
   Authorization Code com PKCE no cliente OAuth2 e solicite os escopos
   `bff:search:read`, `bff:documents:read` ou `bff:documents:write`
   conforme a operação.
4. Para rodar a suíte, instale `bff/requirements-test.txt` em um ambiente Python
   3.12+ e execute `python -m pytest bff/tests` na raiz do capstone.

## Permissões, falhas e operação

- No Search, o BFF usa a credencial exclusiva de leitura. A hidratação em lote
  pelo Paperless aplica as permissões do usuário antes de retornar títulos.
  O filtro por ID mantém a ordem do Search e omite o total upstream. O fallback
  usa o índice legado com a mesma identidade. O cabeçalho de modo de busca
  escolhe o índice e preserva as permissões Django.
- Use `/healthz` para liveness e `/readyz` para readiness. Paperless e o
  volume de recibos são críticos. A perda de Search ou OCR muda o estado para
  degradado. Readiness testa o Paperless sob o primeiro mapeamento Django
  configurado. O fallback de OCR é controlado por `OCR_ACL_FALLBACK_ENABLED`.
- `/metrics` expõe histogramas de latência, erros por upstream e fallbacks.
  Os logs JSON carregam o ID de solicitação e o trace ID. Para uploads, o
  `task_id` retornado conecta `upload_accepted` aos eventos da ACL de OCR.
  Para visualizar os painéis de latência, erros e fallback, combine
  `docker/docker-compose.bff.yml` e `docker/docker-compose.observability.yml`
  após os arquivos base e modernizado. Mantenha as sondas e métricas na rede
  operacional.
- Envie multipart com `Content-Length`, arquivo de até 25 MiB e o cabeçalho
  `Idempotency-Key`. O volume SQLite preserva o recibo após reinício. Se o
  Paperless não confirmar se aceitou o envio, a API retorna 503 e mantém a
  reserva. Repetir a chave enquanto estiver pendente retorna 409. Confirme
  o resultado no Paperless antes de liberar uma reserva ou reenviar o arquivo.
- O Compose local usa HTTP em rede de desenvolvimento e publica o BFF apenas
  em loopback. No híbrido, configure HTTPS nos destinos internos com
  terminação que exija a identidade do cliente. O BFF suporta
  `BFF_UPSTREAM_CA`, `BFF_UPSTREAM_CERT` e `BFF_UPSTREAM_KEY` com
  caminhos montados em `/config`. Restrinja a exposição externa com um
  ingresso HTTPS e configure TLS nas demais conexões internas conforme o
  ambiente.
- Distribua os tokens por cofre de segredos. Rotacione as chaves de assinatura
  com sobreposição no JWKS implantado, reinicie com a nova configuração e
  remova a chave antiga após a expiração dos tokens. Para Search, use o
  procedimento em `paperless-search-service/docs/token-rotation.md`.
