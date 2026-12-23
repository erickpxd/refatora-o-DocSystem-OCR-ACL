---
title: "C4 Nível 2 — PoC da ACL de OCR"
---

O diagrama mostra contêineres e módulos relevantes. Na imagem oficial, servidor
web, worker Celery, scheduler e observador da pasta executam no mesmo contêiner
Docker do Paperless-ngx, embora apareçam separados abaixo por responsabilidade.

**Estado do diagrama:** arquitetura implementada e validada na Atividade 2.
Shadow mode, canário, idempotência persistida, TLS/mTLS e OCR real não fazem
parte deste desenho. A evolução futura aparece separadamente em
[`ocr-migration-sequence-planned.md`](ocr-migration-sequence-planned).

![C4 Nível 2 — PoC da ACL de OCR](/assets/diagrams/rendered/lab03-c4-container-poc.png)

[Fonte PlantUML](/assets/diagrams/plantuml/lab03-c4-container-poc.puml) · [Mermaid original](/assets/diagrams/mermaid/lab03-c4-container-poc.mmd)

O tráfego entre ACL e Mock permanece na rede interna do Compose. Na PoC local
ele usa HTTP com token; TLS ou mTLS é uma decisão para ambientes posteriores.

## Revisão da Atividade 3

- o diagrama mantém PostgreSQL, mídia e Tantivy sob responsabilidade do
  Paperless-ngx;
- o OCR Mock não acessa banco nem volumes do monolito;
- o parser legado continua disponível como rota alternativa;
- a autenticação mostrada é a da PoC, não a solução proposta para produção.

