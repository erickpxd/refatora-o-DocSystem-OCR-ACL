---
title: "Padrões de código"
---

- Preserve as fronteiras por contrato, com validação explícita nas entradas e respostas HTTP.
- Mantenha a política de roteamento, a transformação de dados e o cliente HTTP nas suas responsabilidades existentes.
- Execute os checks do repositório alterado. No capstone, use `ruff check .` e `ruff format --check .`. Nos serviços, consulte `make check`.
- Ao alterar schemas ou rotas, regenere o OpenAPI no serviço e atualize a cópia consumida pelo capstone quando aplicável.

[Referência CI do OCR](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/docs/ci.md) · [Referência CI do Search](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/docs/ci.md)
