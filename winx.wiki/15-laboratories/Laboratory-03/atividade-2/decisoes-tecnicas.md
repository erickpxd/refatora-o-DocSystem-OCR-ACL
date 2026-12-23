---
title: "Decisões técnicas da PoC"
---

## Decisões adotadas

| Tema | Decisão | Justificativa |
|---|---|---|
| Ponto de extensão | entry point `paperless_ngx.parsers` | mecanismo real da versão analisada, sem patch no core |
| Forma da ACL | biblioteca no worker + cliente HTTP | mantém tipos Django fora do serviço |
| Serviço simulado | FastAPI | contrato explícito, validação e OpenAPI |
| Roteamento | feature flag, `allow_remote` e score `30` | ativação reversível e compatível com o registry |
| Rollback | flag desligada seleciona Tesseract | preserva caminho legado |
| Autenticação | Bearer token em `.env` | suficiente para rede local da PoC, sem segredo versionado |
| Falhas ambíguas | falhar sem retry/fallback automático | evita duplicação e resultado autoritativo incerto |
| Arquivo de saída | PDF mínimo simulado quando solicitado | exercita o contrato sem alegar OCR real |
| Isolamento Docker | projeto `paperless_acl_poc` | evita reutilizar volumes do laboratório base |

A motivação e as consequências completas estão no
[ADR 0001](../adr/0001-parser-externo-como-acl-ocr).

## Limitações conhecidas

- o Mock não reconhece texto e não preserva a aparência do documento;
- o PDF retornado é apenas um artefato sintético pesquisável;
- a PoC aceita PDF, PNG, JPEG e TIFF;
- arquivo e resposta são mantidos em memória pelo Mock;
- o PDF em Base64 aumenta o tamanho da resposta;
- não há TLS, mTLS, rotação automática do token ou secret manager;
- não há circuit breaker, retry distribuído ou idempotência persistida;
- o teste completo usou um PDF sintético de uma página;
- o plugin está acoplado ao `ParserProtocol` da versão v3.2.1.

## Alterações após os testes

Durante a validação, um volume PostgreSQL anterior tinha credencial diferente
do novo `.env`. A PoC passou a usar explicitamente o projeto Compose
`paperless_acl_poc`, isolando volumes sem remover dados existentes. O script de
integração também passou a aceitar a resposta de upload desta versão, que
retorna o task id como string JSON.

