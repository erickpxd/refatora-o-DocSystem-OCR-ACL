# Paperless Migration Capstone

Projeto acadêmico em grupo para implantação, observação e análise do [Paperless-ngx](https://docs.paperless-ngx.com/), uma aplicação de gerenciamento de documentos que permite consumir arquivos, executar OCR, organizar metadados e pesquisar o acervo digital.

## Objetivos

O laboratório busca executar o Paperless-ngx localmente com Docker Compose, reconhecer seus componentes e registrar os fluxos principais de upload, OCR, busca e autenticação.

No Capstone, essa base será usada para estudar o sistema legado e planejar uma futura migração com rastreabilidade. A migração em si não faz parte desta etapa: primeiro serão levantados dados, relações, permissões, comportamentos e critérios de validação.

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

Consulte o guia detalhado em [`docs/setup.md`](docs/setup.md).

## Execução rápida

```bash
./scripts/setup.sh
./scripts/start.sh
```

O primeiro comando cria uma `.env` local com segredos aleatórios, valida a configuração e baixa as imagens. Depois que os serviços iniciarem, crie o primeiro superusuário:

```bash
docker compose --env-file .env -f docker/docker-compose.yml exec webserver createsuperuser
```

Acesse <http://localhost:8000> e faça login com a conta criada.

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

## Estrutura do repositório

```text
paperless-migration-capstone/
├── README.md
├── .gitignore
├── .env.example
├── consume/                  # Caixa de entrada local (não versionada)
├── export/                   # Exportações locais (não versionadas)
├── docs/
│   ├── legacy-analysis.md
│   ├── setup.md
│   ├── flows.md
│   └── screenshots/
├── diagrams/
│   ├── upload-flow.md
│   ├── ocr-flow.md
│   ├── search-flow.md
│   └── authentication-flow.md
├── scripts/
│   ├── setup.sh
│   ├── start.sh
│   ├── stop.sh
│   └── logs.sh
└── docker/
    └── docker-compose.yml
```

Os documentos e estados da aplicação ficam em volumes Docker. As pastas `consume/` e `export/` são mantidas no repositório somente por arquivos `.gitkeep`; seu conteúdo é ignorado pelo Git.

## Atividades iniciais

- [x] Criar a estrutura inicial do repositório.
- [x] Configurar Docker Compose com Paperless-ngx, PostgreSQL e broker.
- [x] Separar configurações sensíveis em `.env`.
- [x] Criar scripts de preparação e operação.
- [x] Registrar os fluxos iniciais e diagramas Mermaid.
- [x] Validar localmente a inicialização e a saúde dos três serviços.
- [ ] Criar os usuários e grupos de teste.
- [ ] Importar um conjunto de documentos sem dados sensíveis.
- [ ] Capturar evidências das telas em `docs/screenshots/`.
- [ ] Validar busca por conteúdo, título, tag, tipo e correspondente.
- [ ] Exercitar permissões com ao menos dois perfis de usuário.
- [ ] Registrar limitações, riscos e decisões para a futura migração.

## Equipe

Substitua os campos abaixo pelos integrantes reais e revise as funções ao longo do projeto.

| Integrante | Função inicial | Responsabilidade |
|---|---|---|
| erick monteiro | Infraestrutura | Docker Compose, volumes e observabilidade |
| Erick, Eugenio e Sunamita | Análise funcional | Fluxos de documentos, OCR e busca |
| Eugenio Santana | Dados e migração | Entidades, relacionamentos e critérios de migração |
| Sunamita Santana | Documentação e testes | Evidências, cenários e revisão do repositório |

## Próximos passos

- Executar os cenários descritos em [`docs/flows.md`](docs/flows.md).
- Registrar versões das imagens e resultados do laboratório.
- Construir um inventário dos dados e uma matriz de permissões.
- Definir critérios de aceite, estratégia de backup e plano de reversão.
- Elaborar um mapeamento origem-destino antes de propor qualquer migração.
