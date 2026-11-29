# Troubleshooting do Search · Laboratório 9

**Ensaio local de 29/11/2026, 18h59–19h02 (Recife).** A stack
`paperless-lab9` usou o Paperless 3.2.1, OCR com Tesseract e Search com
SQLite. A busca foi feita pela API do monólito com um documento sintético.
O fallback de busca estava desligado para expor a falha ao cliente.

## Sintoma e causa

O teste inicial encontrou o documento. O script parou apenas o contêiner
`search-service`, preservando seu volume. A consulta seguinte retornou
HTTP 500 porque a ACL não conseguiu conectar a `search-service:8002`.

| Fase | HTTP da API | Documento encontrado | Duração da sonda |
| --- | ---: | --- | ---: |
| Antes da falha | 200 | Sim | 362,6 ms |
| Search parado | 500 | Não | 466,4 ms |
| Após a restauração | 200 | Sim | 195,5 ms |

## Diagnóstico

1. No Grafana, o painel de disponibilidade mostrou `up{job="search-service"}`
   cair de 1 para 0 enquanto a coleta do OCR permaneceu em 1. O Prometheus
   registrou `SearchServiceDown` como `firing` durante a pausa.
2. No Loki, o evento JSON `search.acl.attempt_failed` registrou
   `error_code=search_unavailable`, destino `search-service:8002` e
   `trace_id=9f0d222389c6470f8c6fb910d866a610`. O evento corresponde ao
   HTTP 500 observado no cliente.
3. O Jaeger confirmou traces com relação pai–filho entre cada ACL e seu
   microsserviço em chamadas válidas. O OCR e a busca têm identificadores
   próprios. A etapa que falhou no ensaio foi a conexão da ACL de busca.

## Recuperação

O script iniciou o Search com o mesmo volume SQLite, aguardou seu healthcheck
e repetiu a busca original. A API retornou HTTP 200 e encontrou o mesmo
documento. A coleta voltou a `up=1` e o alerta saiu da lista após nova avaliação
do Prometheus. Uma consulta autenticada ao endereço publicado
`127.0.0.1:8090` confirmou o acesso pela API.

Execute o ensaio com uma pausa de 130 segundos para disparar o alerta.

```bash
LAB9_OUTAGE_SECONDS=130 ./prototype/observability/drill.sh
```

O script salva as sondas em `reports/lab9-drill/` e os logs locais em
`logs/lab9-drill.log`. A [evidência estruturada](evidence/lab9/troubleshooting.json)
e as [capturas do Grafana e Jaeger](evidence/lab9/) registram esta execução.

## Ajustes durante a validação

- O cAdvisor v0.52.1 recebeu os eventos do Docker 29 com cgroup v2, mas não
  achou os arquivos de camada e deixou as métricas de contêiner sem séries.
  O exporter do Lab 9 usa a API de estatísticas do Docker. O Prometheus
  confirmou séries de CPU e memória para ambos os serviços.
- Um marcador aleatório do E2E foi reconhecido com uma letra trocada na
  primeira execução após o pull. O teste bloqueou o deploy. A imagem do
  teste passou a renderizar duas linhas com fontes de formas distintas e
  usa um alfabeto menor. A comparação continua exigindo o marcador exato.
  O Tesseract reconheceu 36 amostras na validação da correção.
