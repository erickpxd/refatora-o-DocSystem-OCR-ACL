---
title: "Visão de infraestrutura"
---

A stack base reúne `webserver`, PostgreSQL e Valkey. O overlay modernizado adiciona OCR, Search e o perfil de ferramentas para backfill. A observabilidade e o BFF são overlays separados.

| Estado | Volume principal |
| --- | --- |
| PostgreSQL e Valkey | `pgdata`, `brokerdata` |
| Arquivos e índice legado | `media`, `data` |
| Índice moderno | `searchdata` |

[Arquitetura C4](/03-architecture/C4-Container) · [Compose](/07-infrastructure/Docker-Compose)
