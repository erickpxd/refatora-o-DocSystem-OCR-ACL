---
title: "Arquitetura TO-BE"
---

O alvo é extrair OCR e busca progressivamente e manter a orquestração do acervo e as permissões sob controle do Paperless.

| Capacidade | Situação |
| --- | --- |
| OCR remoto via ACL, com fallback local | Implementado na stack modernizada |
| Índice Search independente e backfill sob demanda | Implementado |
| Consultas simples via ACL, com revalidação de acesso no Paperless | Disponível quando habilitado |
| Eventos de mudança e reconciliação | Contratos disponíveis no Search. A integração contínua do produtor no Paperless requer comprovação ponta a ponta. |
| Sombra, canário e ampliação de tráfego | Procedimentos descritos no runbook. A passagem depende dos critérios de validação. |

[C4 da stack modernizada](/03-architecture/C4-Container) · [Roadmap](/13-project-management/Roadmap)
