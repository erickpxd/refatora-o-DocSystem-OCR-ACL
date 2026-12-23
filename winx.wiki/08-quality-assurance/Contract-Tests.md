---
title: "Testes de contrato"
---

Em OCR e Search, `make openapi-check` compara a especificação gerada com o arquivo versionado. As suítes verificam também respostas HTTP e validação do schema. O capstone mantém uma cópia do contrato de OCR em `poc/contract/openapi.yaml` para compatibilidade com a ACL e o Mock.

Use `make openapi` no repositório do serviço após mudar rotas ou modelos. Execute os checks no serviço e no consumidor do contrato.

[Contrato OCR](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/openapi.yaml) · [Contrato Search](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-search-service/-/blob/7cf94bb856a0f10a01515001ea1c048fd81c4138/openapi.yaml) · [Contrato da PoC](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/poc/contract/openapi.yaml)
