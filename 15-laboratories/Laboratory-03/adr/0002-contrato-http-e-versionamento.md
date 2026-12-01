---
title: "ADR 0002 — Contrato HTTP e versionamento"
---

- **Estado:** aceito para a fronteira atual; revisar antes do OCR real
- **Data:** 18 de outubro de 2026

## Contexto

A ACL e o OCR Mock precisam evoluir independentemente sem expor objetos Django.
A PoC implementou multipart HTTP com OpenAPI, endpoint `/v1/ocr`, header
`X-Contract-Version: 1.0` e schemas estritos.

## Decisão

Manter o OpenAPI como contrato normativo. Mudanças compatíveis podem adicionar
comportamento opcional sem alterar a interpretação dos campos existentes.
Mudanças incompatíveis exigem novo endpoint principal (`/v2/...`), nova versão
de schema e período explícito de convivência. Deploys devem executar testes de
contrato consumidor/provedor e verificar uma matriz de versões suportadas.

## Justificativa

Versionamento explícito impede que uma atualização do serviço altere
silenciosamente texto, archive ou estados esperados pelo parser.

## Alternativas

- versionar apenas por header: rejeitado como única proteção porque proxies e
  diagnósticos ficam menos claros;
- aceitar campos e formatos livres: rejeitado por transferir erros para a
  persistência;
- compartilhar modelos Python entre os serviços: rejeitado por acoplamento de
  release.

## Consequências

- schemas e compatibilidade passam a fazer parte do pipeline de entrega;
- versões incompatíveis convivem durante a migração;
- OCR assíncrono ou streaming pode exigir v2, em vez de extensão improvisada
  do contrato `1.0`.

