# Evidências do Lab 9

As capturas são da execução local em Docker em 29/11/2026. Os recortes do
pipeline foram extraídos do log do mesmo script chamado pelo GitLab CI. Os
três pushes e o pull por digest usaram um Registry local. As capturas de
Grafana e Jaeger vieram da stack integrada.

| Arquivo | Evidência |
| --- | --- |
| `01-diagrama-ci-cd.png` e `02-diagrama-observabilidade.png` | Pipeline e fluxo dos sinais |
| `03-grafana-metricas.png` | Disponibilidade, respostas, latência média e p95, CPU e memória |
| `04a-grafana-loki-servicos.png` e `04b-grafana-loki-falha.png` | Logs centrais das APIs e evento de falha da ACL |
| `05-jaeger.png` | Trace OCR com spans do Paperless e do OCR Service |
| `06-pipeline-build-test.png` e `07-pipeline-push-deploy.png` | Build, testes, push e deploy verificados localmente |
| `pipeline.json` | Revisões, imagens e resultados das duas execuções E2E |
| `troubleshooting.json` | Sondas, alerta, traces dos dois serviços e amostra de recursos |

O relatório completo está em [Laboratório 9 · Grupo Winx](../../laboratorio-9-winx.pdf).
