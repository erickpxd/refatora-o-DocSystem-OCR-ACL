---
title: "Rastreamento distribuído"
---

O overlay de observabilidade configura coleta OTLP para investigar spans no Jaeger. A ACL de busca pode criar o span raiz da chamada HTTP e propagar o contexto W3C ao Search. O ID de correlação permite acompanhar a integração também nos logs.

Use `make observability-smoke` para verificar a trilha real da ACL de busca até o Search e o Jaeger. Para uploads, confira a correlação do processamento assíncrono pelo ID da tarefa.

[Guia da integração](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docs/observability.md) · [Tracing OCR](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/paperless-ocr-service/-/blob/c5651bdc2bcd71127ece9d4aa612c458d694f7ec/docs/tracing.md)
