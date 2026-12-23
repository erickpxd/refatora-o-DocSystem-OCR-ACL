---
title: "Docker Compose"
---

| Modo | Arquivos ou alvo |
| --- | --- |
| Legado | `docker/docker-compose.yml`, `make up` |
| PoC com OCR Mock | `poc/docker-compose.poc.yml`, `make poc-up` |
| Modernizado | Base + `docker-compose.modernized.yml`, `make modernized-up` |
| Observabilidade | Modernizado + `docker-compose.observability.yml`, `make observability-up` |
| BFF local | Modernizado + `docker-compose.bff.yml`, `make bff-up` |

Valide a combinação escolhida com `docker compose --env-file .env -f ... config --quiet`. Use o alvo de parada correspondente para preservar o estado.

[Compose base](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docker/docker-compose.yml) · [Overlay modernizado](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/f250e083092bacbf150166f971945f25bcc2b339/docker/docker-compose.modernized.yml)
