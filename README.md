# Paperless Migration Capstone

Projeto acadêmico em grupo para implantação, observação e análise do [Paperless-ngx](https://docs.paperless-ngx.com/), uma aplicação de gerenciamento de documentos que permite consumir arquivos, executar OCR, organizar metadados e pesquisar o acervo digital.

## Objetivos

O laboratório busca executar o Paperless-ngx localmente com Docker Compose, reconhecer seus componentes e registrar os fluxos principais de upload, OCR, busca e autenticação.

No Capstone, essa base é usada para estudar o sistema legado e experimentar uma
migração incremental com rastreabilidade. A Atividade 1 produziu o diagnóstico
do OCR. A Atividade 2 adiciona uma PoC reversível de ACL e OCR Mock, sem executar
OCR real nem iniciar migração de produção. A Atividade 3 formaliza contratos,
fases, métricas e rollback; as fases futuras permanecem apenas planejadas.

## Laboratório 7 — integração e migração

Este repositório concentra a orquestração das atividades em grupo do
Laboratório 7: testes Paperless/ACL, chamadas HTTP reproduzíveis, backfill
idempotente Paperless → Search, manifesto JSONL e ensaio de rollback limitado
às projeções do índice moderno. O Paperless permanece fonte de verdade e
nenhuma migração autoritativa é executada pelos comandos de evidência.

Documentação oficial: <https://docs.paperless-ngx.com/>

## Tecnologias

- Paperless-ngx, pela imagem oficial no GitHub Container Registry;
- Docker Engine e Docker Compose;
- PostgreSQL;
- Valkey, broker compatível com o protocolo Redis usado no processamento assíncrono;
- Tesseract/OCRmyPDF, fornecidos pela imagem do Paperless-ngx para OCR;
- Markdown e Mermaid para documentação e diagramas;
- Git e GitHub ou GitLab para versionamento e colaboração.

## Pré-requisitos

- Docker Engine em execução;
- Docker Compose v2 (`docker compose`);
- Git;
- porta local `8000` disponível;
- armazenamento livre para imagens, documentos e volumes Docker.

Consulte o [guia de configuração na Wiki](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/setup).

## Execução rápida

```bash
./scripts/setup.sh
./scripts/start.sh
```

O primeiro comando cria uma `.env` local com segredos aleatórios, valida a configuração e baixa as imagens. Depois que os serviços iniciarem, crie o primeiro superusuário:

```bash
docker compose --env-file .env -f docker/docker-compose.yml exec webserver python manage.py createsuperuser
```

Acesse <http://localhost:8000> e faça login com a conta criada.

### Stack modernizada

O overlay modernizado mantém a UI/API do Paperless como fachada e troca o OCR
por um microsserviço real através da ACL. Também inicia a fundação persistente
do Search Service:

```bash
make modernized-up
make healthcheck
make services-test
```

Os contratos Swagger são servidos em `/docs` dentro de cada contêiner. OCR e
Search ficam somente na rede interna do Compose; a integração do usuário ocorre
pela UI/API do Paperless. Os repositórios `paperless-ocr-service` e
`paperless-search-service` devem estar clonados ao lado deste repositório.

O backfill do índice moderno roda como ferramenta interna e inicia em modo de
leitura. Configure `PAPERLESS_API_TOKEN` e use `make search-backfill-dry-run`;
`make search-backfill` aplica upserts e grava o manifesto em `migration/`, e
`make search-backfill-rollback` remove somente as projeções desse manifesto.

### Operação do ambiente

```bash
# Iniciar
./scripts/start.sh

# Parar sem apagar os dados
./scripts/stop.sh

# Reiniciar os serviços
docker compose --env-file .env -f docker/docker-compose.yml restart

# Visualizar containers e estado de saúde
docker compose --env-file .env -f docker/docker-compose.yml ps

# Acompanhar todos os logs (Ctrl+C encerra somente a visualização)
./scripts/logs.sh

# Acompanhar apenas a aplicação
./scripts/logs.sh webserver
```

> Não use `docker compose down -v` no fluxo normal: a opção `-v` remove os volumes persistentes e os dados do laboratório.

## Observabilidade da integração

A stack modernizada é observável de ponta a ponta: toda linha de log das ACLs
carrega um `trace_id` que é também enviado ao OCR e ao Search Service
(`X-Request-ID` e `traceparent`), então uma busca ou um documento se segue do
monólito até o serviço.

```bash
make healthcheck                 # inclui OCR e Search Service, a partir do webserver
make acl-stats SINCE=1h          # sucesso, fallback para o legado e latência das ACLs
make acl-check                   # alerta manual (código de saída 1 fora dos limites)
make trace ID=<trace_id>         # linha do tempo: monólito + OCR + Search Service
make observability-up            # Grafana, Loki, Prometheus e Jaeger (127.0.0.1)
make observability-smoke         # fumaça: a ACL é a raiz da trace no Jaeger
```

Consultas prontas (`jq`, LogQL), o painel do Grafana, os limites de alerta e as
limitações estão em [`docs/observability.md`](docs/observability.md).

## PoC da ACL de OCR

A execução da PoC usa um projeto Compose isolado e mantém o parser Tesseract
original disponível:

```bash
./poc/scripts/setup-poc.sh
./poc/scripts/start-poc.sh
./poc/scripts/test-poc.sh
./poc/scripts/test-integration.sh
```

Consulte na Wiki as [instruções da PoC](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/poc/README), a
[arquitetura](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-2/arquitetura-acl) e os
[resultados observados](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-2/resultados-poc).

## Roteamento de buscas (ACL de busca)

A UI/API pode responder consultas simples pelo Search Service mediante a flag
`SEARCH_ACL_ENABLED` (padrão `false` — legado puro, rollback imediato). Falha
do serviço degrada para o índice Tantivy; permissões e paginação continuam no
monólito. A fronteira completa, a política de roteamento, os diagramas
C4/de sequência e as limitações estão em
[docs/search-routing.md](docs/search-routing.md).

## Teste de integração ponta a ponta

`make upload-search-e2e` envia um documento com marcador único, espera a tarefa
do Celery, confere o conteúdo gravado e a busca, no modo legado e no
modernizado (OCR Service + busca roteada), numa stack descartável. Relatório
JSON/JUnit em `reports/e2e-upload-search/`; detalhes em
[docs/e2e-upload-search.md](docs/e2e-upload-search.md).

## Migração e rollback

O [runbook de migração e rollback](docs/migration-runbook.md) conduz o operador
por pré-condições e backup (`make backup`), habilitação e validação da ACL de
OCR, backfill, Search em sombra → canário → pleno e o rollback de cada etapa,
com os critérios de entrada e de passagem de cada fase.

## Integração contínua

[![pipeline status](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/pipelines/status/main.svg)](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/pipelines)

O pipeline definido em [`.gitlab-ci.yml`](.gitlab-ci.yml) roda em cada push e
em cada merge request, e valida somente o que este repositório possui:

| Job | Etapa | O que verifica |
| --- | ----- | -------------- |
| `lint` | `lint` | `ruff check .` e `ruff format --check .` sobre `poc/acl`, `poc/search_acl`, `poc/ocr-mock`, `poc/tests` e `scripts/`, com as regras fixadas no [`ruff.toml`](ruff.toml) e a versão do Ruff fixada no [`requirements-ci.txt`](requirements-ci.txt) |
| `test` | `test` | `./poc/scripts/test-poc.sh`: a suíte de contratos e unidades da PoC, com OCR mockado — não exige o serviço OCR irmão vivo |
| `compose` | `test` | `docker compose config` da base, da base + modernizada (com e sem a camada de observabilidade) e da base + PoC, com `.env.example` copiado para `.env` como env dummy (pega regressões das Issues 1 e 2) |

O `lint` roda primeiro e derruba a pipeline em segundos quando falha; `test` e
`compose` correm em paralelo depois dele. O clone do Paperless-ngx v3.2.1 que a
suíte importa é baixado para `.ci/` (ignorado pelo Git e pelo lint).

### Reproduzir localmente

Os mesmos comandos da pipeline, na mesma ordem:

```bash
# lint
pip install -r requirements-ci.txt
ruff check . && ruff format --check .

# testes (uma vez: clonar o Paperless-ngx oficial na tag usada pela CI)
git clone --depth 1 --branch v3.2.1 https://github.com/paperless-ngx/paperless-ngx.git .ci/paperless-ngx
PAPERLESS_SOURCE_DIR="$PWD/.ci/paperless-ngx" ./poc/scripts/test-poc.sh

# compose
cp .env.example .env
docker compose --env-file .env -f docker/docker-compose.yml config --quiet
docker compose --env-file .env -f docker/docker-compose.yml -f docker/docker-compose.modernized.yml config --quiet
docker compose --env-file .env -f docker/docker-compose.yml -f docker/docker-compose.modernized.yml -f docker/docker-compose.observability.yml config --quiet
docker compose --env-file .env -f docker/docker-compose.yml -f poc/docker-compose.poc.yml config --quiet
```

`cp .env.example .env` não é cosmético: o compose base declara
`env_file: ../.env` no `webserver` e, sem esse arquivo, `config` termina com
exit 1. Como a CI nasce sem `.env` (é ignorado pelo Git), copiar o exemplo
resolve a interpolação e as `env_file` — e ainda prova que `.env.example`
continua cobrindo tudo que o compose exige.

### Convenção de merge

Nenhuma alteração é mesclada em `main` com a pipeline vermelha: os três jobs
têm de passar. No GitLab isso se garante em
**Settings → Repository → Protected branches → `main` → "Pipeline must
succeed"**; enquanto essa proteção não estiver habilitada, a regra vale como
convenção de equipe — quem revisa não aprova um MR com pipeline falhando, e
quem implementa não mescla com pipeline pendente ou vermelha.

> O projeto é privado no GitLab: o badge acima só renderiza para quem está
> autenticado. O histórico completo fica em
> [Pipelines](https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx/-/pipelines).

## Estrutura do workspace

```text
ds5/
├── capstone-paperless-ngx/   # legado, ACL e orquestração Compose
│   ├── poc/
│   ├── scripts/
│   └── docker/
├── paperless-ocr-service/    # OCR real e implantável independentemente
├── paperless-search-service/ # índice persistente e API independente
└── winx.wiki/                # arquitetura, decisões e evidências
```

Os documentos e estados da aplicação ficam em volumes Docker. As pastas `consume/` e `export/` são mantidas no repositório somente por arquivos `.gitkeep`; seu conteúdo é ignorado pelo Git.

### Documentação na Wiki

A documentação, os diagramas, as evidências e as capturas de tela são mantidos
no [repositório da Wiki](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/home), separado do código:

- [configuração do ambiente](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/setup);
- [análise do sistema legado](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/legacy-analysis);
- [fluxos funcionais](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/flows);
- [Atividade 1](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-1);
- [Atividade 2](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-2);
- [Atividade 3](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-3);
- [Links para entrega](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/entregas);
- [ADRs](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/adr/0001-parser-externo-como-acl-ocr);
- [capturas de tela](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/screenshots/README).
- [arquitetura modernizada](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/architecture/README).

Para editar a documentação localmente, clone a Wiki ao lado deste repositório:

```bash
git clone git@gitlab.com:jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx.wiki.git
```

## Atividades iniciais

- [x] Criar a estrutura inicial do repositório.
- [x] Configurar Docker Compose com Paperless-ngx, PostgreSQL e broker.
- [x] Separar configurações sensíveis em `.env`.
- [x] Criar scripts de preparação e operação.
- [x] Registrar os fluxos iniciais e diagramas Mermaid.
- [x] Validar localmente a inicialização e a saúde dos três serviços.
- [x] Mapear integrações e fronteiras reais do OCR na versão v3.2.1.
- [x] Criar o diagrama C4 Nível 2 e registrar a decisão em ADR.
- [x] Implementar parser externo, ACL, contrato HTTP e OCR Mock.
- [x] Adicionar autenticação, timeout, validação e feature flag.
- [x] Executar 16 testes automatizados da PoC.
- [x] Validar upload real passando por Celery, ACL, Mock e persistência/indexação.
- [x] Revisar o contrato OpenAPI contra a ACL e o OCR Mock.
- [x] Planejar as fases Strangler Fig, métricas, SLOs provisórios e rollback.
- [x] Registrar ADRs para versionamento, idempotência, autenticação e OCR real.
- [ ] Criar os usuários e grupos de teste.
- [ ] Importar um conjunto de documentos sem dados sensíveis.
- [x] Capturar e organizar as [evidências visuais na Wiki](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/screenshots/README).
- [ ] Validar busca por conteúdo, título, tag, tipo e correspondente.
- [ ] Exercitar permissões com ao menos dois perfis de usuário.
- [x] Registrar limitações, riscos e decisões para a futura migração.
- [ ] Coletar baseline quantitativa do OCR legado com corpus representativo.
- [ ] Implementar OCR real em ambiente de teste, após aprovação do planejamento.
- [ ] Executar shadow mode e canário somente após seus critérios de entrada.

## Equipe

Substitua os campos abaixo pelos integrantes reais e revise as funções ao longo do projeto.

| Integrante | Função inicial | Responsabilidade |
|---|---|---|
| Erick Monteiro | Infraestrutura e análise funcional | Docker Compose, observabilidade e fluxo de processamento |
| Eugenio Santana | Dados, migração e análise funcional | Entidades, relacionamentos e critérios de migração |
| Sunamita Santana | Documentação, testes e análise funcional | Evidências, cenários e revisão do repositório |

## Atividades do Capstone

- [Atividade 1 — diagnóstico e integrações](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-1);
- [Atividade 2 — arquitetura e resultados da PoC](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-2);
- [Atividade 3 — planejamento da migração](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-3).

## Próximos passos

- Revisar os [resultados da PoC](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-2/resultados-poc) com a equipe.
- Aprovar ou revisar o [ADR 0001](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/adr/0001-parser-externo-como-acl-ocr).
- Aprovar os [contratos e interfaces](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-3/interfaces-contratos),
  o [roadmap](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-3/roadmap-migracao) e o
  [plano de rollback](https://gitlab.com/groups/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/-/wikis/docs/laboratorio-3/atividade-3/plano-validacao-rollback).
- Medir a baseline do legado e calibrar os SLOs provisórios.
- Definir infraestrutura de identidade, idempotência e observabilidade antes de
  substituir o Mock por OCR real.
- Não iniciar shadow ou canário antes de cumprir os critérios de entrada do
  roadmap.

## Laboratório 9

O [guia de deploy](docs/deployment.md) descreve o pipeline, a inicialização
da stack integrada e o acesso ao painel de OCR e Search.
