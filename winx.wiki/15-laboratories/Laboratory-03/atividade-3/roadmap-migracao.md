---
title: "Roadmap de migração incremental do OCR"
---

O roadmap aplica Strangler Fig ao limite `ParserProtocol`/`ParserRegistry`.
Somente as fases 0 e 1 possuem evidências atuais. As fases 2 a 5 são planos e
não representam funcionalidades implementadas.

## Visão geral

| Fase | Estado em 18/10/2026 | Resultado autoritativo |
|---|---|---|
| 0 — Diagnóstico | Concluída para arquitetura; baseline quantitativa pendente | OCR legado |
| 1 — ACL e PoC | Concluída em ambiente local | OCR Mock apenas no ambiente da PoC |
| 2 — OCR real | Não iniciada | OCR legado |
| 3 — Shadow Mode | Não iniciada | OCR legado |
| 4 — Canary Release | Não iniciada | por coorte controlada |
| 5 — Consolidação | Não iniciada | a decidir com evidências |

## Fase 0 — Diagnóstico

- **Objetivo:** compreender o fluxo real, dependências e melhor ponto de
  interceptação.
- **Escopo:** Paperless-ngx v3.2.1 no commit analisado; upload, Celery,
  parsers, persistência e busca.
- **Atividades:** inventariar chamadas, tarefas, sinais, ORM, filesystem e
  índice; documentar fronteiras e riscos; formar corpus sintético; medir o
  legado.
- **Dependências:** código oficial fixado e ambiente reproduzível.
- **Entregáveis:** diagnóstico da Atividade 1, sequência atual e baseline.
- **Riscos:** inferir comportamento sem execução; atualizar o Paperless sem
  revalidar a análise; corpus não representativo.
- **Critérios de sucesso:** versão e commit identificados; fluxo sustentado por
  referências de código; ponto de extração escolhido; baseline funcional e de
  desempenho registrada.
- **Critério para avançar:** revisão técnica do diagnóstico e aprovação do
  parser externo como seam.
- **Rollback:** não se aplica a tráfego; corrigir documentação e manter o
  legado intacto.
- **Status atual:** arquitetura e integrações concluídas na Atividade 1. A
  baseline quantitativa de desempenho/qualidade do OCR legado ainda deve ser
  coletada antes da Fase 2.

## Fase 1 — ACL e PoC

- **Objetivo:** provar uma chamada real do monolito por uma ACL reversível, sem
  executar OCR real.
- **Escopo:** parser externo, cliente HTTP, contrato `1.0`, FastAPI Mock,
  Compose local e testes.
- **Atividades:** registrar entry point; implementar `ParserProtocol`; validar
  DTOs, token, timeout e checksums; executar upload pelo endpoint real; testar
  retorno ao Tesseract com a flag desligada.
- **Dependências:** Fase 0, imagem Paperless v3.2.1, Docker Compose, PostgreSQL e
  Valkey.
- **Entregáveis:** código da PoC, OpenAPI, C4, ADR 0001, 16 testes e evidência
  integrada.
- **Riscos:** Mock mascarar custo do OCR real; token estático; arquivo em
  memória/Base64; acoplamento ao protocolo da versão analisada.
- **Critérios de sucesso:** seleção real pelo registry; fluxo API → Celery →
  ACL → Mock → persistência/indexação; contrato e falhas testados; legado
  preservado.
- **Critério para avançar:** PoC revisada, contrato aceito e pendências de
  segurança/idempotência priorizadas.
- **Rollback:** `OCR_ACL_ENABLED=false` e recriação do contêiner da aplicação;
  confirmar seleção do `RasterisedDocumentParser`.
- **Status atual:** concluída no ambiente local. Evidência registrada em
  [`resultados-poc.md`](../atividade-2/resultados-poc). Não representa OCR
  real ou prontidão de produção.

## Fase 2 — OCR real

- **Objetivo:** substituir internamente o Mock por um motor OCR real sem mudar
  o contrato consumido pela ACL, salvo necessidade formalmente versionada.
- **Escopo:** novo serviço, dependências OCR, armazenamento temporário,
  segurança, observabilidade e corpus de validação; sem migração de tráfego
  autoritativo.
- **Atividades:** escolher motor após benchmark; implementar adaptador do
  contrato; separar liveness/readiness; adicionar idempotência; definir
  retenção e limpeza; testar PDF/imagens, documentos grandes, idiomas e falhas;
  executar análise de segurança.
- **Dependências:** baseline da Fase 0; contrato revisado; infraestrutura de
  segredos/TLS; corpus representativo; capacidade dimensionada.
- **Entregáveis:** serviço OCR real em ambiente de teste, testes de contrato,
  benchmark, runbook e ADRs atualizados.
- **Riscos:** divergência de texto, alto uso de CPU/memória, arquivos grandes,
  licenças, timeouts e incompatibilidade de archive.
- **Critérios de sucesso:** conformidade integral com a versão suportada;
  integridade dos artefatos; SLOs provisórios atingidos no corpus; nenhum
  acesso direto ao banco/modelos do monolito.
- **Critério para avançar:** contrato, segurança, capacidade e comparação de
  qualidade aprovados; política idempotente demonstrada.
- **Rollback:** retirar o serviço real do endpoint da ACL e manter 100% do
  tráfego autoritativo no legado; preservar amostras e métricas para análise.
- **Status atual:** não iniciada.

## Fase 3 — Shadow Mode

- **Objetivo:** comparar o serviço real com o OCR legado sem permitir que o
  resultado experimental altere documentos ou busca.
- **Escopo:** coorte representativa e sem dados sensíveis indevidos; execução
  paralela com legado autoritativo.
- **Atividades:** duplicar a solicitação de forma controlada; correlacionar
  resultados; medir texto, páginas, archive, latência e recursos; armazenar
  somente métricas/redações necessárias; investigar divergências.
- **Dependências:** Fase 2, isolamento dos resultados shadow, idempotência,
  capacidade adicional e política de privacidade/retenção.
- **Entregáveis:** relatório comparativo, dashboards, limiares recalibrados e
  lista de incompatibilidades.
- **Riscos:** duplicar custo; vazar texto em logs; introduzir latência no caminho
  legado; confundir resultado shadow com autoritativo.
- **Critérios de sucesso:** legado permanece fonte única; nenhuma escrita
  experimental em PostgreSQL/mídia/Tantivy; métricas completas por coorte;
  divergências dentro dos limites aprovados.
- **Critério para avançar:** janela de estabilidade cumprida e revisão humana
  das divergências críticas concluída.
- **Rollback:** desligar apenas a execução shadow; não há restauração de
  documentos porque o resultado externo não é persistido.
- **Status atual:** não iniciada.

## Fase 4 — Canary Release

- **Objetivo:** tornar o OCR externo autoritativo para uma coorte pequena e
  reversível.
- **Escopo:** seleção explícita por workflow, MIME, tag técnica ou percentual
  estável; expansão em degraus somente após aprovação.
- **Atividades:** definir coortes e guardrails; ativar alertas; testar rollback;
  iniciar em baixo percentual; comparar com controle; ampliar gradualmente.
- **Dependências:** Fase 3 aprovada; observabilidade; suporte operacional;
  inventário exato dos documentos da coorte; runbook ensaiado.
- **Entregáveis:** registro de coortes, métricas por caminho, decisões de cada
  aumento e ensaio de recuperação.
- **Riscos:** roteamento incorreto, erro silencioso de OCR, índice inconsistente,
  fila crescente e fallback duplicado.
- **Critérios de sucesso:** SLOs atingidos durante a janela; 100% dos sucessos
  persistidos e indexados; nenhuma perda de original; regressões críticas zero.
- **Critério para avançar:** aprovação explícita após cada degrau e evidência de
  rollback/reprocessamento.
- **Rollback:** congelar expansão, desabilitar rota externa para novos
  documentos, drenar tarefas conhecidas e recuperar a coorte afetada pelo
  procedimento documentado.
- **Status atual:** não iniciada.

## Fase 5 — Consolidação

- **Objetivo:** estabilizar o novo caminho e decidir se o legado pode ser
  reduzido ou desativado.
- **Escopo:** expansão gradual, operação, suporte, custos, atualização da
  arquitetura e ciclo de vida do legado.
- **Atividades:** ampliar coortes; revisar SLOs; automatizar reconciliação;
  manter janela de rollback; remover dependências somente após aceite; revisar
  plano de desastre.
- **Dependências:** canário estável por período acordado, auditoria, capacidade,
  suporte e aprovação das partes responsáveis.
- **Entregáveis:** relatório final, runbooks permanentes, arquitetura alvo,
  plano de desativação ou convivência.
- **Riscos:** remoção prematura do fallback, dependências ocultas, aumento de
  custo e perda da capacidade de reprocessar documentos históricos.
- **Critérios de sucesso:** metas sustentadas, reconciliação sem pendências,
  custos conhecidos, recuperação testada e aceite formal.
- **Critério para concluir:** decisão explícita sobre o legado baseada em
  evidências; backup e restauração testados; documentação operacional entregue.
- **Rollback:** reduzir o percentual ou voltar ao legado dentro da janela de
  compatibilidade. Após eventual desativação, usar a estratégia de recuperação
  aprovada e artefatos preservados.
- **Status atual:** não iniciada.

## Marcos e dependências

```text
Diagnóstico + baseline
        ↓
PoC da ACL validada
        ↓
Contrato, segurança e idempotência aprovados
        ↓
OCR real validado em ambiente de teste
        ↓
Shadow sem escrita autoritativa
        ↓
Canário por coortes e degraus
        ↓
Consolidação ou convivência controlada
```

Nenhuma fase deve avançar apenas por calendário. Os critérios de saída, as
métricas e a capacidade de rollback têm precedência.

