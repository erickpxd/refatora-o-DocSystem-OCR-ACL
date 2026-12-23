---
title: "Modelo de ameaças"
---

| Ameaça | Controle a verificar |
| --- | --- |
| Chamada direta a OCR ou Search com credencial indevida | Rede interna e Bearer validado no serviço |
| Exposição de um ID de documento por busca remota | Interseção dos resultados com a visibilidade no Paperless |
| Sobrecarga por arquivos, lotes ou consultas | Limites de corpo, páginas, lote, taxa e timeout |
| Vazamento de segredos ou texto do acervo | Redação de logs e uso de fixtures sintéticas |
| Projeção de busca obsoleta | Backfill, reconciliação e fallback ao legado |

Inclua API, worker, integrações HTTP, broker e volumes nas revisões de fronteira. Valide os controles na configuração efetivamente implantada.

[Arquitetura C4](/03-architecture/C4-Container) · [Testes de integração](/08-quality-assurance/Integration-Tests)
