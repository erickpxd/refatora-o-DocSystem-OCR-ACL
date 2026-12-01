---
title: "Arquitetura da modernização"
---

| Componente | Responsabilidade | Estado no código consultado |
| --- | --- | --- |
| Paperless | SPA, API, IAM, ingestão, persistência e busca local | Fachada principal da implantação |
| OCR Service | Extração de texto e geração de PDF pesquisável por HTTP | Integrado ao parser externo por ACL |
| Search Service | Índice persistente e consulta por HTTP | Roteamento de consultas simples por ACL, desligado por padrão |
| BFF | API de composição de busca, documentos e uploads | Overlay local opcional, com contrato e IAM de usuário documentados à parte |

A ACL roda dentro do Paperless. O OCR e o Search não dependem do código interno um do outro. O backfill copia projeções por APIs, e o Paperless segue como fonte de verdade.

- [Situação inicial](/03-architecture/AS-IS-Architecture) e [arquitetura alvo](/03-architecture/TO-BE-Architecture).
- [C4 Contexto](/03-architecture/C4-Context), [Contêineres](/03-architecture/C4-Container), [Componentes](/03-architecture/C4-Component) e [Sequências](/03-architecture/Sequence-Diagrams).
- [Checklist histórico de sprint](/03-architecture/Sprint-Checklist) · [Limites dos repositórios](/06-development/Repository-Boundaries)
- [Fontes e instruções de renderização](/03-architecture/Diagram-Sources)
