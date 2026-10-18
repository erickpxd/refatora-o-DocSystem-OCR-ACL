# AI-Guidelines.md — Diretrizes de Uso de Inteligência Artificial
**Projeto:** Paperless Migration Capstone (SD6)  
**Equipe:** Erick Monteiro, Eugenio Santana, Sunamita Santana  
**Escopo:** Modernização dos módulos de OCR e Busca do Paperless-ngx via Strangler Fig Pattern  

---

## 1. Objetivo e Princípios
Este documento rege a utilização responsável, ética e técnica de ferramentas de Inteligência Artificial generativa no projeto **Paperless Migration Capstone**. 

Princípios centrais:
- **Responsabilidade Integral Humana:** A equipe assume 100% da responsabilidade pelo funcionamento, segurança e manutenibilidade do código entregue.
- **Segurança Operacional:** Blindagem total contra vazamento de credenciais do Paperless-ngx, segredos de ambiente e dados ingeridos.
- **Preservação Arquitetural:** O uso de IA deve respeitar as restrições do Capstone: manter o IAM integrado existente e focar exclusivamente no desacoplamento de OCR e Search via Strangler Fig Pattern e Anti-Corruption Layer (ACL).

---

## 2. Ferramentas Autorizadas e Papéis

| Ferramenta | Classificação | Responsáveis / Casos de Uso Autorizados |
| :--- | :--- | :--- |
| **GitHub Copilot / Gemini Code Assist** | Assistente de IDE | **Erick, Eugenio, Sunamita:** Geração de boilerplate de microsserviços, sugestão de sintaxe Dockerfile e estruturação de testes unitários. |
| **Google Gemini / Claude / ChatGPT** | LLM Conversacional | **Sunamita:** Elaboração de diagramas C4 em formato Mermaid e refinamento de documentação (`docs/`).<br>**Erick:** Troubleshooting de containers a partir de logs sanitizados.<br>**Eugenio:** Mapeamento de contratos de dados e modelos da ACL. |

---

## 3. Casos de Uso Permitidos por Domínio

1. **Modelagem de Arquitetura (`docs/laboratorio-3/diagrams/`):**
   - Criação de diagramas Mermaid baseados no modelo C4 para ilustrar a extração do OCR Service e Search Service coexistindo com o monólito Django.
2. **Infraestrutura e Conteinerização (`docker/` e `scripts/`):**
   - Criação de Dockerfiles multi-stage para os novos microsserviços e parametrização de healthchecks no `docker-compose.yml`.
3. **Camada Anticorrupção e Adapters:**
   - Construção de adaptadores que interceptam o fluxo de arquivos consumidos da pasta `consume/` e os despacham para o novo serviço de OCR.
4. **Qualidade e Testes:**
   - Geração de fixtures sintéticas, payloads de teste e cenários de erro (timeouts de rede, arquivos inválidos, filas congestionadas no broker Valkey).

---

## 4. Restrições e Proibições Estritas

- 🚫 **PROIBIDO vazar arquivos `.env` ou segredos:** Nunca compartilhe em prompts chaves geradas pelo `./scripts/setup.sh`, senhas de conexão ao PostgreSQL (`POSTGRES_PASSWORD`), chaves de API ou a chave de sessão do Django.
- 🚫 **PROIBIDO enviar documentos reais:** Nenhum arquivo PDF, scan ou imagem real colocado em `consume/` deve ter seu texto copiado em ferramentas de IA. Utilize apenas dados sintéticos (*Lorem Ipsum*).
- 🚫 **PROIBIDO o redesenho do IAM:** É expressamente vetado instruir a IA a substituir ou refatorar o núcleo de autenticação/autorização de usuários do Paperless-ngx.
- 🚫 **PROIBIDO "Blind Commit":** É terminantemente proibido aceitar código ou configurações geradas por IA sem leitura atenta linha por linha e teste no ambiente Docker local.

---

## 5. Exemplos Práticos de Aplicação no Repositório

### 5.1 Exemplo Permitido: Geração de Teste para a ACL do OCR
* **Cenário:** Sunamita precisa testar como o adaptador do Paperless-ngx se comporta caso o novo microserviço de OCR caia.
* **Prompt Válido:**
  > *"Gere um teste unitário em Python utilizando unittest.mock simulando uma falha HTTP 503 (Service Unavailable) ao enviar um documento multipart para o endpoint `/api/v1/ocr/process`. O teste deve assegurar que a Anti-Corruption Layer captura o erro e lança a exceção controlada `OCRProcessingFallbackException` sem interromper a execução do worker."*
* **Ação Humana Obrigatória:** Revisar o teste gerado, integrar à pasta de testes do componente, validar se as importações são compatíveis com a versão do Python em uso e rodar os testes localmente.

### 5.2 Exemplo Permitido: Diagrama Mermaid do Strangler Fig Pattern
* **Cenário:** Documentar em `docs/laboratorio-3/diagrams/ocr-flow.md` a transição de upload do monólito para o novo serviço.
* **Prompt Válido:**
  > *"Gere um diagrama de sequência Mermaid ilustrando o Strangler Fig Pattern: o usuário envia um documento pela UI do Paperless-ngx, o monólito recebe e delega o processamento via REST para o novo 'OCR Microservice Pool', que processa o texto e devolve o status para atualização no PostgreSQL."*

### 5.3 Exemplo Proibido: Depuração de Conexão com Vazamento de Segredos
* **Cenário Errado:** Erro ao conectar no Valkey/Postgres.
* **Prompt Proibido:**
  > *"Meu compose quebrou. Aqui está meu .env com PAPERLESS_SECRET_KEY=123456 e POSTGRES_PASSWORD=segredo_real e os logs com os nomes dos usuários: [conteúdo colado]. Como conserto?"*
* **Forma Correta:** Isolar apenas a linha do traceback (ex: `ConnectionRefusedError: [Errno 111] Connect call failed ('127.0.0.1', 6379)`), substituir credenciais por texto fictício e solicitar orientação sobre rede entre contêineres Docker.

---

## 6. Procedimento de Validação Humana (Human-in-the-Loop)

Todo Pull Request deve respeitar os seguintes portões de qualidade:
1. **Verificação de Compilação e Execução Local:** O código gerado deve executar sem erros utilizando os scripts operacionais padrão (`./scripts/start.sh`).
2. **Revisão por Pares Obrigatória:** PRs abertos com código assistido por IA devem ser revisados e aprovados por pelo menos um colega de equipe (Erick, Eugenio ou Sunamita).
3. **Declaração no Pull Request:** Todo PR deve conter a seção preenchida:

```markdown
### Rastreabilidade de IA (AI-Assisted)
- **Houve auxílio de IA nesta entrega?** [x] Sim  [ ] Não
- **Ferramenta utilizada:** (ex: GitHub Copilot / Gemini)
- **Artefatos afetados:** (ex: docs/laboratorio-3/diagrams/ocr-flow.md, teste unitário do adapter OCR)
- **Validação humana realizada:** Código testado localmente via Docker Compose; alucinações de bibliotecas corrigidas; asserts manuais verificados.
- [x] Confirmo que nenhum dado sensível (.env, credenciais ou documentos) foi inserido em prompts.
```
