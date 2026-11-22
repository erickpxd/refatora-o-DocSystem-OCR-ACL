# Guia de Execução — Laboratório 8 (Atividade #2: Feature Toggles & Armadilhas de Migração)

**Equipe:** Sunamita Santana, Erick Monteiro e Eugenio Santana  
**Disciplina:** Desenvolvimento de Software 6 (SD6) — Jala University  
**Projeto:** Modernização Híbrida do Paperless-ngx (Strangler Fig Pattern)

---

## 1. Estrutura de Arquivos do Laboratório 8

```text
capstone-paperless-ngx/
├── COMO_RODAR_LAB8.md                                         # Este guia passo a passo
├── docker-compose.yml                                         # Compose integrado (FlagSmith + OCR + Search + Toggles)
├── docker/docker-compose.modernized.yml                       # Overlay modernizado com Feature Flags
├── Makefile                                                   # Atalhos: make prototype-test, make toggles-test, etc.
├── prototype/
│   ├── toggles/                                               # Feature Flags (FlagSmith + Env Fallback + Frontend/Backend)
│   ├── observability/                                         # Logs estruturados JSON e coletor de métricas (p50/p95/p99)
│   ├── tests/
│   │   ├── contract/test_contracts.py                         # 11 testes automatizados de contrato (OpenAPI 3.1 + Schemas)
│   │   └── e2e/test_critical_flows_e2e.py                     # 5 cenários E2E (OCR, Busca, Visualização, JWT, Índice e Rollback)
│   ├── reports/                                               # Relatórios gerados (JSON, JUnit XML e JSONL)
│   ├── run_all_tests.py                                       # Executor unificado de todos os testes e métricas
└── 
```

---

## 2. Execução Rápida (Suíte Completa: Contrato + E2E + Rollback + Observabilidade)

Você pode rodar todos os **16 testes automatizados** (11 de Contrato + 5 E2E) diretamente com o Python 3.12 local sem precisar aguardar o build completo do Docker.

Abra o terminal e execute:

```bash
cd /home/sunamita/Projeto-Paperless-DS6/capstone-paperless-ngx
python3 prototype/run_all_tests.py
```

Ou usando o `Makefile`:

```bash
cd /home/sunamita/Projeto-Paperless-DS6/capstone-paperless-ngx
make prototype-test
```

### O que esse comando faz:
1. Executa os **11 testes de contrato** (`prototype/tests/contract/test_contracts.py`);
2. Executa os **5 cenários E2E ponta a ponta** (`prototype/tests/e2e/test_critical_flows_e2e.py`) cobrindo **OCR**, **Busca**, **Visualização**, **Expiração de JWT**, **Inconsistência de Índice com Reconciliação**, **Fallback 503** e **Ensaio de Rollback**;
3. Imprime no terminal a tabela consolidada de **latência (`p50`, `p95`, `avg`) e taxa de erro**;
4. Salva automaticamente os artefatos de evidência em `prototype/reports/`:
   - `prototype/reports/test_execution_report.json`
   - `prototype/reports/junit_report.xml`
   - `prototype/reports/structured_logs.jsonl`
   - `prototype/reports/observability_metrics.json`

---

## 3. Como Rodar Cada Parte Individualmente

### 3.1. Inspecionar a Comutação de Feature Toggles (Frontend SPA & Backend Gateway)
Mostra as rotas e componentes de UI comutando dinamicamente entre o **Modo Moderno (`true`)** e o **Modo Rollback (`false`)**:

```bash
cd /home/sunamita/Projeto-Paperless-DS6/capstone-paperless-ngx
python3 -m prototype.toggles.inspect_state
# (ou: make toggles-test)
```

### 3.2. Rodar Apenas os Testes de Contrato (OpenAPI 3.1 & Schemas HTTP)
```bash
cd /home/sunamita/Projeto-Paperless-DS6/capstone-paperless-ngx
python3 prototype/tests/contract/test_contracts.py
# (ou: make contract-test)
```

### 3.3. Rodar Apenas os Testes E2E nos Fluxos Críticos (OCR, Busca, Visualização e Rollback)
```bash
cd /home/sunamita/Projeto-Paperless-DS6/capstone-paperless-ngx
python3 prototype/tests/e2e/test_critical_flows_e2e.py
# (ou: make e2e-test)
```

### 3.4. Visualizar os Logs Estruturados JSON e as Métricas Coletadas
```bash
cd /home/sunamita/Projeto-Paperless-DS6/capstone-paperless-ngx

# Ver os 32 logs estruturados JSON (com timestamp, correlation_id, feature_flag_state, flow, duration_ms):
cat prototype/reports/structured_logs.jsonl

# Ver o relatório de métricas (p50, p95, p99, taxa de erro e auditoria de rollback):
python3 -m json.tool prototype/reports/observability_metrics.json
```

---

## 4. Como Rodar a Stack Real no Docker Compose

Para subir os containers reais (`webserver` com ACL, `ocr-service` com Tesseract 5.3.0, `search-service` com FastAPI/SQLite, `db` PostgreSQL 18 e `broker` Valkey 9):

### 4.1. Subir os Containers da Stack Modernizada
*(Nota: Usamos `PAPERLESS_PORT=8095` caso a porta `8000` ou `8090` já esteja ocupada por outro container na máquina)*:

```bash
cd /home/sunamita/Projeto-Paperless-DS6/capstone-paperless-ngx

PAPERLESS_PORT=8095 docker compose --env-file .env \
  -f docker/docker-compose.yml \
  -f docker/docker-compose.modernized.yml up -d
```

*(Opcional: Para subir também o servidor **FlagSmith UI/API** na porta `8005`, adicione `--profile flagsmith` antes do `up -d`)*.

### 4.2. Verificar Saúde e Consumo de Recursos dos Containers
```bash
# Status e healthchecks dos containers:
docker compose --env-file .env -f docker/docker-compose.yml -f docker/docker-compose.modernized.yml ps

# Consumo real de CPU e Memória RAM:
docker stats --no-stream paperless_capstone-webserver-1 paperless_capstone-ocr-service-1 paperless_capstone-search-service-1 paperless_capstone-db-1 paperless_capstone-broker-1

# Healthcheck direto dos microsserviços FastAPI:
docker exec paperless_capstone-ocr-service-1 curl -s http://localhost:8001/api/v1/ocr/health
docker exec paperless_capstone-search-service-1 python3 -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8002/health').read().decode())"
```

### 4.3. Executar Ensaio de Rollback Real via Variáveis de Ambiente no Docker Compose
Para desativar imediatamente os microsserviços modernos e reverter para o fluxo legado do monólito (Tesseract local + Busca/Visualização legadas):

```bash
cd /home/sunamita/Projeto-Paperless-DS6/capstone-paperless-ngx

OCR_ACL_ENABLED=false \
FF_SEARCH_MICROSERVICE_ENABLED=false \
FF_VIEW_MICROSERVICE_ENABLED=false \
PAPERLESS_PORT=8095 \
docker compose --env-file .env \
  -f docker/docker-compose.yml \
  -f docker/docker-compose.modernized.yml up -d webserver
```

Para reativar o fluxo moderno após o rollback:

```bash
OCR_ACL_ENABLED=true \
FF_SEARCH_MICROSERVICE_ENABLED=true \
FF_VIEW_MICROSERVICE_ENABLED=true \
PAPERLESS_PORT=8095 \
docker compose --env-file .env \
  -f docker/docker-compose.yml \
  -f docker/docker-compose.modernized.yml up -d webserver
```

### 4.4. Consultar Logs Reais dos Microsserviços no Docker
```bash
docker logs --tail 20 paperless_capstone-ocr-service-1
docker logs --tail 20 paperless_capstone-search-service-1
```



## Atividade #1 — E2E com navegador e serviços reais

Execute `make browser-e2e` na raiz do repositório com Docker, Docker Compose
e Python 3 disponíveis. O alvo compila um contêiner Playwright com Chromium
e sobe Paperless, OCR, Search, PostgreSQL e Valkey em um projeto Compose
temporário, com credenciais e volumes próprios.

O teste faz login na interface, envia uma imagem sintética pelo widget de
upload e aguarda a persistência do texto reconhecido. Em seguida, prepara
uma projeção com um termo exclusivo do índice moderno, pesquisa esse termo
na interface e abre o documento retornado. O termo exclusivo e o fallback
desativado comprovam o uso do Search Service. Os logs da ACL confirmam o
OCR remoto pelo mesmo ID da tarefa retornado no upload.

As evidências ficam em `prototype/reports/browser/`. A pasta contém JUnit,
eventos JSONL e tempos por etapa, o registro de sucesso do OCR e uma captura
dos resultados exibidos. `scripts/test-browser-e2e.sh /caminho/da/pasta`
permite escolher o destino. `make prototype-test` continua executando
os casos de contrato e os cenários do protótipo.
