---
title: "Diagnóstico de problemas"
---

| Sintoma | Primeira verificação |
| --- | --- |
| UI indisponível na subida | `make status`, migrations e log do `webserver` |
| Upload aceito e tarefa não concluída | Worker, Valkey, status da tarefa e eventos da ACL |
| OCR remoto recusado | Token, versão do contrato, MIME, limite e disponibilidade do serviço |
| Busca vazia ou divergente | Política, flags, atualização da projeção, permissões e fallback |
| Search em 503 | Contexto da rota. Verifique armazenamento no health check e credencial do escopo em chamadas de negócio. |

Correlacione o sintoma com a versão em execução e com os logs. Se o fluxo depender de serviço indisponível, use o [plano de rollback](/05-migration/Rollback-Plan).

[Comandos de observação](/10-observability/Logging)
