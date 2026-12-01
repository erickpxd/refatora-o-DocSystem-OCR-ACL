---
title: "Ambiente local"
---

Após `make setup`, use `.env.example` para conferir as variáveis. Defina segredos locais distintos para OCR e Search. Declare as flags explicitamente. Ative `OCR_ACL_ENABLED` para testar o serviço remoto. Ative `SEARCH_ACL_ENABLED` somente após popular o índice e preparar a comparação.

```bash
make modernized-up
HEALTHCHECK_REQUIRE_MODERNIZED=1 make healthcheck
make modernized-logs SERVICE=ocr-service
```

Use `make modernized-down` para encerrar preservando volumes. A PoC com Mock usa `make poc-setup`, `make poc-up` e `make poc-down`.

[Variáveis](/07-infrastructure/Environment-Variables) · [Perfil histórico da PoC](/15-laboratories/Laboratory-03/poc/README)
