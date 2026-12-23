---
title: "Configuração do OCR Service"
---

A execução isolada usa `.env.example` e `docker compose up --build -d`. Configure `OCR_SERVICE_TOKEN`, idiomas em `OCR_SERVICE_DEFAULT_LANGUAGE` e `OCR_SERVICE_AVAILABLE_LANGUAGES` e limites em `OCR_SERVICE_MAX_UPLOAD_BYTES`, `OCR_SERVICE_MAX_PAGES` e `OCR_SERVICE_TIMEOUT_SECONDS`.

Os padrões do contrato são 15 MiB por upload e 50 páginas. TIFF com vários frames conta cada frame como página. A stack integrada usa `ocr-service:8001` pela rede interna e configura a ACL no Paperless.

[Ambiente de exemplo](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/.env.example) · [Execução isolada](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/docs/standalone.md)
