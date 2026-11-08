# Arquitetura da modernização

Este diretório da Wiki mantém os artefatos da arquitetura executável. Os
diagramas descrevem a stack orquestrada pelo repositório
`capstone-paperless-ngx` e os microsserviços independentes de OCR e Search.

## Limites identificados

| Componente | Papel | Estado |
|---|---|---|
| Paperless-ngx | UI, API, IAM, ingestão, metadados e coordenação Celery | Legado em execução |
| ACL de OCR | Traduz o protocolo interno de parser para o contrato HTTP v1 | Integrada ao legado |
| OCR Service | OCR real com Tesseract, PDF e imagens | Implementado e containerizado |
| Search Service | Índice independente e API de consulta | Fundação persistente; ainda sem roteamento da UI |

O ACL não é um microsserviço: é um adaptador instalado no processo do legado e
permanece em `capstone-paperless-ngx/poc/acl`. As unidades implantáveis ficam
nos repositórios `paperless-ocr-service` e `paperless-search-service`.

- [C4 — Contexto](c4-context.md)
- [C4 — Contêineres](c4-container.md)
- [Sequência de upload, OCR e consulta](sequence-frontend-ocr.md)
- [Auditoria do checklist](sprint-checklist.md)
- [Repositórios independentes](repositories.md)

## Comunicação escolhida

O upload usa a API REST do Paperless, e Paperless usa Celery/Valkey para tirar o
OCR do ciclo síncrono da requisição. Dentro da tarefa, a ACL chama o OCR Service
por REST porque precisa receber texto e artefato antes de persistir o documento.
Isso combina mensageria para trabalho demorado com contrato síncrono no limite
do serviço. Kafka/RabbitMQ seriam adequados para eventos de indexação e
notificações, mas adicioná-los nesta PoC duplicaria o broker existente sem um
consumidor de negócio que justificasse a operação.

O fluxo atual é orquestrado pelo Paperless/Celery, o que preserva transação,
retry e visibilidade do legado durante o Strangler Fig. Coreografia passa a ser
vantajosa quando OCR e Search puderem reagir a eventos versionados sem acessar
internos do monólito; antes disso, aumentaria consistência eventual e
dificultaria rollback.
