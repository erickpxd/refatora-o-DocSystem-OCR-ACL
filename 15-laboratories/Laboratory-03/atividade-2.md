---
title: "Atividade 2 — PoC da Anti-Corruption Layer"
---

Esta atividade implementa e valida uma PoC que conecta o fluxo real do
Paperless-ngx a um OCR Mock por meio de um parser externo e de uma ACL.

[[_TOC_]]

## Arquitetura implementada

`Upload → Celery → ConsumerPlugin → ParserRegistry → ACL → OCR Mock → persistência e indexação`

O Tesseract original permanece disponível. A seleção do parser externo é
controlada por feature flag e pelas regras reais do registry.

## Entregas

| Entrega | Documento ou código |
|---|---|
| Arquitetura da ACL | [Descrição da arquitetura](/15-laboratories/Laboratory-03/atividade-2/arquitetura-acl) |
| Diagrama C4 Nível 2 | [C4 da PoC](/15-laboratories/Laboratory-03/diagrams/c4-container-poc) |
| Contrato HTTP versionado | [Contrato ACL ↔ OCR Mock](/15-laboratories/Laboratory-03/atividade-2/contrato-http) |
| Código-fonte da PoC | [Diretório `poc/`](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/tree/main/poc) |
| Decisões, limitações e riscos | [Decisões técnicas](/15-laboratories/Laboratory-03/atividade-2/decisoes-tecnicas) |
| Testes e integração | [Resultados da PoC](/15-laboratories/Laboratory-03/atividade-2/resultados-poc) |
| Evidência reproduzível | [Execução integrada](/15-laboratories/Laboratory-03/evidence/integration-run-2026-10-18) |
| Capturas de tela | [Catálogo de capturas](/15-laboratories/Laboratory-03/screenshots/README) |

## Resultado

Os testes registrados validaram o parser externo, o contrato, os cenários de
falha e uma execução iniciada no endpoint real do monolito. Os resultados
detalhados distinguem o que foi testado do que permanece planejado.

## Estado

- [x] ACL e OCR Mock implementados.
- [x] Fluxo integrado validado com documento sintético.
- [x] Feature flag e retorno ao parser legado validados.
- [ ] OCR real — fora do escopo desta PoC.
