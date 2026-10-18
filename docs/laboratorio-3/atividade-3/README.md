# Atividade 3 — Migração segura e incremental

Esta atividade formaliza o próximo passo do Strangler Fig sem implementar OCR
real nem migração de produção.

## Artefatos

- [Interfaces e contratos](interfaces-contratos.md);
- [Roadmap de migração](roadmap-migracao.md);
- [Plano de validação e rollback](plano-validacao-rollback.md);
- [Sequência planejada](../diagrams/ocr-migration-sequence-planned.md);
- [Contrato OpenAPI implementado](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/blob/main/poc/contract/openapi.yaml);
- [Evidência da auditoria do contrato](../evidence/contract-audit-2026-10-18.md);
- [ADRs](../adr/).

## Estado

- [x] Revisar OpenAPI contra cliente ACL e OCR Mock.
- [x] Separar interfaces observadas, implementadas e planejadas.
- [x] Definir fases 0 a 5, critérios de avanço e rollback.
- [x] Propor métricas e SLOs identificados como não medidos.
- [x] Documentar runbooks de falha e recuperação.
- [x] Revisar C4 da PoC e criar sequência futura.
- [x] Registrar decisões de contrato, fallback/idempotência, autenticação e OCR real.
- [ ] Coletar baseline quantitativa do legado.
- [ ] Implementar e validar OCR real em ambiente de teste.
- [ ] Executar shadow mode e canário.

Os itens pendentes pertencem a fases futuras e não foram executados nesta
atividade.

## Checklist de conformidade

- [x] Endpoints, métodos, DTOs, MIME types, headers e autenticação revisados.
- [x] Timeouts, limites, checksums, estados e erros documentados.
- [x] Divergência do `422` automático do FastAPI registrada com evidência.
- [x] Interfaces Paperless → parser → serviço → ConsumerPlugin separadas.
- [x] Persistência e indexação mantidas sob responsabilidade do monolito.
- [x] Roadmap das fases 0 a 5 com dependências, critérios e rollback.
- [x] Shadow, canário e OCR real identificados como não implementados.
- [x] Métricas e SLOs provisórios diferenciados de resultados medidos.
- [x] Sete cenários de rollback e recuperação documentados.
- [x] C4 atual revisado e sequência futura criada separadamente.
- [x] ADRs de contrato, fallback/idempotência, autenticação e OCR real criados.
- [x] Links Markdown e configuração Compose validados.
- [x] Testes reais da PoC reexecutados: `16 passed, 1 warning`.
- [x] Clone oficial permanece limpo no commit/tag analisado.
- [x] Nenhuma funcionalidade futura, commit ou push realizado.

