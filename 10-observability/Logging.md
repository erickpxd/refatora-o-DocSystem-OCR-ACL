---
title: "Logs"
---

As ACLs e os serviços emitem eventos estruturados. Use `trace_id` e o ID de requisição para relacionar tentativa, resposta e fallback. No upload via BFF, `task_id` liga a aceitação à ingestão assíncrona.

```bash
make modernized-logs SERVICE=ocr-service
make trace ID=<trace_id>
```

Registre nomes de eventos, tempos e códigos de erro nas evidências. Remova credenciais e conteúdo de documentos.

[Eventos e consultas](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docs/observability.md)
