# Deploy do Capstone · Laboratório 9

O monólito Paperless recebe uploads e consultas pela API. A ACL encaminha a
extração ao OCR e consulta o Search, que persiste a projeção no SQLite. O
ensaio usa dados sintéticos, OCR e Search reais e fallbacks desligados.

## Estrutura

| Caminho | Conteúdo |
| --- | --- |
| `.gitlab-ci.yml` | Pipeline principal e inclusão do job `lab9-delivery` |
| `prototype/ci-cd/` | Job GitLab, lock das revisões, build, override, inicialização e healthchecks |
| `prototype/observability/` | Compose, Prometheus, alertas, métricas de contêiner, dashboard e ensaio |
| `docker/observability/` | Configuração compartilhada do Alloy, Loki e provisionamento do Grafana |
| `logs/` | Exportações locais ignoradas pelo Git. Loki persiste seus dados no volume Compose `logs` |
| `docs/evidence/lab9/` | Evidência da execução do laboratório |

## CI/CD no GitLab

1. Configure um runner Docker que aceite Docker-in-Docker em rede isolada. A
   imagem do job usa Compose v2.33.0. Habilite o Container Registry e proteja
   a branch de entrega para habilitar a publicação.
2. Em **Settings → CI/CD → Job token permissions** dos dois projetos irmãos,
   adicione o projeto Capstone à allowlist. O usuário que inicia o pipeline
   precisa ter acesso de leitura aos dois repositórios.
3. O job de entrega roda depois de lint e testes existentes. Ele verifica as
   revisões de OCR e Search em `prototype/ci-cd/services.lock`, constrói três
   imagens e executa o protótipo e o E2E real. O E2E usa uma imagem raster
   sintética, aguarda a ingestão, confirma o texto, projeta o documento e
   testa a busca pela API do monólito.
4. Em push de branch protegida o job autentica com as variáveis predefinidas
   do Registry, publica as três imagens, faz pull por digest e valida o
   deploy com o mesmo E2E em nova stack descartável. O manifesto
   `reports/lab9-ci/images.env` guarda os três digests do deploy validado.
   Branches comuns e merge requests executam build e testes.
5. Build, healthcheck, contrato, E2E, push ou verificação de deploy com
   código diferente de zero falham o job. O GitLab coleta os relatórios JUnit
   e as evidências produzidas mesmo em jobs com falha. A stack de verificação
   usa credenciais e volumes próprios e é descartada no fim do job.

[Permissões do job token no GitLab](https://docs.gitlab.com/ci/jobs/ci_job_token/) ·
[Autenticação do Container Registry](https://docs.gitlab.com/user/packages/container_registry/authenticate_with_container_registry/)

## Subir o ambiente integrado local

Use Linux com Docker Engine, Compose v2.24.4 ou superior, Bash, Git e
Python 3 com `venv`. Mantenha os repositórios `paperless-ocr-service` e
`paperless-search-service` ao lado do Capstone. O build usa os arquivos
versionados no commit fixado de cada microsserviço.

O ZIP de entrega inclui snapshots com o arquivo `.lab9-revision`. O
pipeline usa esse arquivo para identificar o Capstone e conferir a revisão
dos microsserviços quando executado de dentro do ZIP extraído.

```bash
./prototype/ci-cd/pipeline.sh
./prototype/ci-cd/start.sh
./prototype/ci-cd/healthcheck.sh
```

O primeiro comando constrói e testa as imagens e gera o manifesto local.
O segundo cria `.env.lab9` com credenciais aleatórias, valida Compose e
Prometheus, sobe a stack e verifica seus endpoints. Execuções posteriores
reutilizam as credenciais e os dados do projeto `paperless-lab9`. Para subir
com o manifesto de um job remoto, faça login no Registry e use o mesmo
`LAB9_IMAGES_FILE=/caminho/images.env` ao invocar os scripts locais.

| Interface | Endereço padrão |
| --- | --- |
| Paperless | http://127.0.0.1:8090/ |
| API do monólito | http://127.0.0.1:8090/api/ |
| Dashboard Grafana | http://127.0.0.1:3000/d/capstone-lab9/capstone-lab9-ocr-e-search |
| Prometheus | http://127.0.0.1:9090/targets |
| Jaeger | http://127.0.0.1:16686/ |

O login local do Paperless é `lab9` com `PAPERLESS_ADMIN_PASSWORD`. O Grafana
usa `admin` com `GRAFANA_ADMIN_PASSWORD`. Ambos os valores ficam em
`.env.lab9`. OCR, Search e Loki são acessados pela rede interna. A busca
exposta em `GET /api/documents/?text=<marcador>` usa a projeção do Search.

### Reproduzir build, push e deploy sem GitLab

```bash
docker run --rm -d --name paperless-lab9-registry \
  -p 127.0.0.1:5059:5000 registry:2
LAB9_REGISTRY_PREFIX=127.0.0.1:5059/lab9 ./prototype/ci-cd/pipeline.sh
./prototype/ci-cd/start.sh
```

O Registry local recebe as mesmas imagens que passaram pelo E2E. O segundo
E2E usa os digests publicados. Preserve o Registry para novos pulls durante
a demonstração. Execute o comando abaixo para encerrar a stack e preservar
os volumes.

```bash
source prototype/ci-cd/compose.sh
"${lab9_compose[@]}" down
```

## Observabilidade

- Alloy lê stdout/stderr do projeto Compose usando o proxy somente leitura
  do Docker. Loki centraliza os logs JSON do OCR, Search e ACL. As
  linhas das ACLs recebem o `trace_id`, que pode ser pesquisado no Loki.
- As ACLs propagam `traceparent` e os dois serviços exportam spans por
  OTLP HTTP ao Jaeger. Uma busca e um processamento OCR geram traces
  próprios. Consulte a trace pelo identificador do evento correspondente.
- Prometheus coleta `/metrics` dos dois serviços. A coleta do OCR usa o
  Bearer do serviço via arquivo montado. O exporter `container-metrics`
  coleta CPU cumulativa e memória de OCR e Search usando a API de
  estatísticas do Docker via proxy. O dashboard mostra disponibilidade,
  respostas HTTP, p95, média, CPU, memória e logs.
- Alertas de disponibilidade ficam pendentes antes de disparar. O
  `SearchServiceDown` e o `OcrServiceDown` exigem dois minutos com
  `up == 0`. A avaliação ocorre no Prometheus, sem envio por Alertmanager.

[API de estatísticas do Docker](https://docs.docker.com/reference/cli/docker/container/stats/)

## Exercício de recuperação

```bash
LAB9_OUTAGE_SECONDS=130 ./prototype/observability/drill.sh
```

A busca inicial encontra um documento sintético. O script para o Search,
executa a mesma busca e espera o Prometheus registrar a perda de coleta.
Em seguida restaura o contêiner com o mesmo volume, repete a consulta e
confirma a volta do scrape. Consulte o [relatório](troubleshooting-lab9.md)
e as [capturas](evidence/lab9/).
