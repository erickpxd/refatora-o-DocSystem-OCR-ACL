---
title: "Rede"
---

A API do Paperless é o ponto de entrada da UI na porta configurada por `PAPERLESS_PORT` (8000 por padrão). OCR e Search usam DNS do Compose e portas internas 8001 e 8002. O backfill alcança Paperless e Search no contexto de rede da stack.

O BFF local publica em loopback, assim como as interfaces de observabilidade do overlay. Os overlays de debug dos serviços isolados são próprios para chamadas locais.

[Overlay de rede](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docker/docker-compose.modernized.yml) · [Topologia](/03-architecture/C4-Container)
