---
title: laboratorio-4
---
## Atividade #1 - Aplicando o modelo dos 12 fatores à modernização do Paperless-ngx

### Tarefas

#### 1. Diagnóstico de sistemas legados com foco no aplicativo de 12 fatores.

Na seguinte tabela temos o diagnóstico do estado atual do sistema, focando nos módulos OCR e de Search.

| **Factor 12FA** | **Como o Paperless-ngx é gerenciado HOJE?** | **Problema ou limitação atual** | **Oportunidade de melhoria** |
|-----------------|---------------------------------------------|---------------------------------|------------------------------|
| **1. Base de Código (Codebase)** | Repositório único, um monólito usando Django, onde o OCR, Search, IAM e UI residem no mesmo código-fonte.   | Alto acoplamento funcional; alterações no OCR ou Search exigem o deploy e o ciclo de release com todo o monólito. | Separar o código-fonte dos novos microsserviços de OCR e Search em repositórios isolados, mantendo uma única base de código por serviço que pode ser implementada em múltiplos ambientes. |
| **2. Dependências (Dependencies)** | Dependências do Python geradas juntas no monólito, como Django; Tesseract/OCR; Tantivy/Search; instaladas globalmente na única imagem Docker. | Conflitos de bibliotecas/versões; imagem pesada contendo pacotes não utilizados por todas as funções.  | Declarar e isolar explicitamente as dependências de cada novo serviço (ex.: dependências de OCR isoladas do mecanismo de Search Tantivy/Elasticsearch). |
| **3. Configurações (Config)** | Variáveis de ambiente configuradas no arquivo ‘.env’ global e lidas diretamente pelo Django e pelos scripts do servidor. | Risco de vazamento das credenciais: ‘POSTGRES_PASSWORD’, ‘PAPERLESS_SECRET_KEY’ e dificuldade para alterar parâmetros de um serviço sem reiniciar todo o monólito. | Armazenar e injetar estritamente configurações e segredos específicos via variáveis de ambiente/Docker Compose por contêiner. |
| **4. Serviços de Apoio (Backing services)** | O banco de dados PostgreSQL e o broker Valkey (Redis) são tratados de forma misturada como recursos locais/globais da aplicação. | Acesso direto e acoplado da lógica de OCR e Search às tabelas do banco de dados relacional e ao broker Valkey. | Tratar o banco relacional, os novos bancos dos microsserviços e filas de mensageria (RabbitMQ/Kafka) como recursos anexados (attached resources) acessíveis por URL/credenciais via rede. |
| **5. Build, Release, Run** | Estágios de build e execução estão frequentemente misturados na compilação e inicialização do contêiner monolítico do Django. | Impossibilidade de fazer rollback rápido de um módulo específico (ex.: apenas a Search) sem afetar o processamento de OCR. | Separar estritamente o pipeline de CI/CD em etapas distintas: Build (geração de imagens), Release (combinação do build com variáveis de ambiente) e Run (execução dos containers). |
| **6. Processos (Processes)** | O monólito executa a aplicação web e workers em segundo plano fortemente dependentes do mesmo estado em memória/disco local. | Falta de escalabilidade horizontal independente do worker de OCR e de retenção de estado em arquivos locais. | Executar os novos microsserviços como processos stateless e sem compartilhamento de memória/arquivos locais, persistindo arquivos e resultados em storage de apoio. |
| **7. Vínculo de Portas (Port binding)** | A aplicação expõe tudo pela interface web/API do Django escutando na porta principal do contêiner monolítico. | Os módulos internos de OCR e Search não possuem portas/endpoints próprios para serem consumidos de forma isolada. | Exportar os novos serviços de OCR e Search via portas independentes (Port Binding) e disponibilizá-los por um API Gateway. |
| **8. Concorrência (Concurrency)** | A concorrência do processamento de OCR e indexação depende de múltiplos workers configurados no mesmo ambiente do monólito. | Gargalos de CPU/Processamento do OCR impactam diretamente o desempenho e o tempo de resposta da UI e do mecanismo de Search. | Dimensionar o paralelismo escalando horizontalmente múltiplos contêineres do OCR Microservice Pool e do Search Microservice Pool de forma independente.   |
| **9. Descartabilidade (Disposability)** | A inicialização do monólito exige checagens pesadas de banco, migrações completas de schema e inicialização do índice. | Inicialização lenta dos workers e risco de corrupção ou interrupção de tarefas de OCR no desligamento do container. | Maximizar a robustez com inicializações rápidas (fast startup) e encerramento gracioso (graceful shutdown), devolvendo mensagens à fila caso o serviço caia. |
| **10. Paridade Dev/Prod (Dev/prod parity)** | O ambiente local de desenvolvimento muitas vezes usa SQLite ou atalhos que diferem das imagens de produção com PostgreSQL e Valkey. | Bugs e discrepâncias em consultas do mecanismo de busca ou permissões de IAM entre o ambiente local e o de produção.   | Manter os ambientes de desenvolvimento, testes e produção o mais parecidos possível utilizando orquestração via Docker Compose padronizada em todos os ciclos. |
| **11. Logs** | Logs de OCR, buscas, autenticação e erros são gravados em arquivos locais do contêiner ou misturados no ‘stdout’ do Django. | Dificuldade para rastrear erros ocorridos especificamente no processamento assíncrono de OCR de um documento. | Tratar logs como fluxos contínuos de eventos (event streams), direcionando o ‘stdout/stderr’ de cada container para ferramentas de observabilidade e centralização. |
| **12. Processos de Administração (Admin processes)** | Tarefas administrativas (ex.: reindexação do índice de busca Tantivy ou migrações do banco) são rodadas por scripts internos do Django. | Risco de scripts administrativos locais divergirem das bibliotecas ou schemas da versão em execução.   | Executar tarefas de administração e manutenção (ex.: re-index de documentos) como processos isolados e pontuais (one-off processes) no mesmo ambiente das releases. |


#### 2. Plano de Adoção e Priorização dos 12 Fatores de Autômatos Fatores

Na próxima tabela descrevemos o plano de adoção de priorização dos 12 Fatores, informando quais serão implementados primeiro e quais ficarão para depois, com claras justificativas e considerando o impacto das decisões nos módulos OCR e Search.

<table>
<tr>
<td>

**Factor 12FA**
</td>
<td>

**Fase de adoção (iniciação / desenvolvimento / implantação / futuro)**
</td>
<td>

**Ação concreta**
</td>
<td>

**Justificação**
</td>
<td>

**Prioridade (Alta / Média / Baixa)**
</td>
</tr>
<tr>
<td>

**1. Base de Código (Codebase)**
</td>
<td>Iniciação</td>
<td>Criar repositórios ou diretórios isolados para os microsserviços de reconhecimento de texto e mecanismo de pesquisa.</td>
<td>Permite versionamento e evolução independentes do monólito legado.</td>
<td>Alta</td>
</tr>
<tr>
<td>

**2. Dependências (Dependencies)**
</td>
<td>Iniciação</td>
<td>Isolar bibliotecas de processamento e mecanismos de busca em configurações Docker específicas.</td>
<td>Evita conflitos com as dependências integradas ao sistema monolítico.</td>
<td>Alta</td>
</tr>
<tr>
<td>

**3. Configurações (Config)**
</td>
<td>Desenvolvimento</td>
<td>Armazenar senhas do banco e segredos em variáveis de ambiente específicas por contêiner.</td>
<td>Protege credenciais sensíveis e evita vazamentos em arquivos estáticos.</td>
<td>Alta</td>
</tr>
<tr>
<td>

**4. Serviços de Apoio (Backing services)**
</td>
<td>Desenvolvimento</td>
<td>Conectar o banco de dados e o broker de filas aos novos módulos apenas por endereços de rede</td>
<td>Desacopla o processamento assíncrono e a persistência do serviço principal.</td>
<td>Alta</td>
</tr>
<tr>
<td>

**5. Build, Release, Run**
</td>
<td>Implantação</td>
<td>Criar scripts automatizados separando a construção da imagem da sua execução.</td>
<td>Garante que o lançamento de um novo recurso não afete as demais áreas.</td>
<td>Média</td>
</tr>
<tr>
<td>

**6. Processos (Processes)**
</td>
<td>Desenvolvimento</td>
<td>Desenvolver a extração de texto e a indexação sem guardar estado fixo no contêiner.</td>
<td>Facilita a recuperação e evita perdas caso o serviço reinicie abruptamente.</td>
<td>Alta</td>
</tr>
<tr>
<td>

**7. Vínculo de Portas (Port binding)**
</td>
<td>Desenvolvimento</td>
<td>Expor os novos microsserviços em portas próprias acessadas via camada de integração.</td>
<td>Habilita a comunicação direta e o roteamento independente das requisições principais.  </td>
<td>Alta</td>
</tr>
<tr>
<td>

**8. Concorrência (Concurrency)**
</td>
<td>Futuro</td>
<td>Escalar o número de instâncias do serviço de extração visual de texto no orquestrador local.</td>
<td>Aumenta a capacidade de processamento paralelo sob alta carga de documentos.</td>
<td>Baixa</td>
</tr>
<tr>
<td>

**9. Descartabilidade (Disposability)**
</td>
<td>Implantação</td>
<td>Configurar os workers em segundo plano para devolverem tarefas à fila caso caiam.</td>
<td>Aumenta a resiliência no processamento de arquivos pesados</td>
<td>Média</td>
</tr>
<tr>
<td>

**10. Paridade Dev/Prod (Dev/prod parity)**
</td>
<td>Iniciação</td>
<td>Utilizar o orquestrador local padronizando a execução dos contêineres.</td>
<td>Previne erros de integração entre os módulos desacoplados no ambiente local.</td>
<td>Alta</td>
</tr>
<tr>
<td>

**11. Logs**
</td>
<td>Implantação</td>
<td>Direcionar mensagens de erro para a saída padrão e usar ferramentas de observabilidade.</td>
<td>Facilita a depuração de falhas assíncronas isoladas sem depender da interface primária.  </td>
<td>Média</td>
</tr>
<tr>
<td>

**12. Processos de Administração (Admin processes)**
</td>
<td>Futuro</td>
<td>Executar tarefas de reconstrução do índice de busca como processos independentes e pontuais.</td>
<td>Separa a manutenção administrativa do fluxo normal da aplicação de pesquisa.</td>
<td>Baixa</td>
</tr>
</table>

