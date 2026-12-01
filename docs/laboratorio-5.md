---
title: laboratorio-5
---
# Atividade #1 - Integração Legacy - Padrões modernos e de comunicação

## Objetivos

- **Identifique e justifique o uso de orquestração e coreografia no Projeto Final.**
- **Analise o fluxo de upload de documentos entre os sistemas legados e modernizados.**
- **Represente visualmente as interações entre os serviços em ambos os contextos (legado vs. moderno).**

## Análise de Orquestração e Coreografia

No nosso projeto capstone estamos utilizando uma abordagem híbrida, onde aplicamos a orquestração ou coreografia de acordo com as necessidades de cada processo do sistema. Em fluxos síncronos e determinísticos, aplicamos o orquestrador para atuar como um maestro que gerencia os serviços, quem assume esse papel é a ACL ou o API Gateway. O orquestrador envia comandos diretos a serviços específicos, aguarda obrigatoriamente a resposta e decide o próximo passo do sistema, como liberar ou barrar uma consulta. Isso é vital para garantir que regras de autorização do IAM e validações de borda sejam estritamente impostas antes que qualquer dado seja processado. Aplicamos a coreografia em pipelines assíncronos de processamento de dados, que são descentralizados e orientados a eventos. Nessa abordagem, usamos um message broker; é útil para a realização de tarefas pesadas em background, evitando travar o fluxo principal do sistema. Na coreografia, nenhum microsserviço controla o outro diretamente. Em vez disso, cada serviço escuta tópicos na fila, processa autonomamente suas tarefas no próprio ritmo e emite um novo evento de conclusão. Isso maximiza o baixo acoplamento, o nivelamento de carga e a resiliência operacional do sistema.

<table>
<tr>
<th>

**Partes do Projeto Capstone**
</th>
<td>

**Modelo Adotado**
</td>
<td>

**Justificativa Sólida e Razões Técnicas**
</td>
</tr>
<tr>
<td>

**Borda e Validação de Segurança (API Gateway :left_right_arrow: IAM / IDP)**
</td>
<td>Orquestração</td>
<td>O API Gateway age como o coordenador central. Para solicitações recebidas da UI, como uma consulta no ‘/api/search’, o gateway invoca obrigatoriamente o módulo de IAM/ACL para autenticar o usuário e validar suas permissões globais e por objeto. O fluxo exige resposta imediata e determinística: se o IAM rejeitar, o gateway cancela a chamada instantaneamente antes de acionar o Search.  </td>
</tr>
<tr>
<td>

**Ingestão e Upload de Documento (UI / Monólito :left_right_arrow: Storage)**
</td>
<td>Orquestração</td>
<td>A camada de ingestão inicial do monólito orquestra a validação do arquivo enviado via upload, a gravação de seus bytes no storage persistente e o registro do seu estado inicial no banco de dados relacional. É necessário um controle síncrono/coordenado nesse primeiro momento para retornar ao usuário uma confirmação imediata de que o arquivo foi recebido com sucesso.</td>
</tr>
<tr>
<td>

**Processamento de Extração de Texto (OCR Microservice Pool)**
</td>
<td>Coreografia</td>
<td>Após o upload, o sistema publica um evento, por exemplo: ‘DocumentUploaded’, no broker Valkey. O OCR Service reage a essa mensagem autonomamente, extrai o texto do PDF/imagem pesado em segundo plano sem travar a UI do usuário e emite o evento ‘OcrCompleted’ ao finalizar. Trata-se de uma tarefa intensiva em CPU/GPU que não exige que um orquestrador fique aguardando em tempo real.</td>
</tr>
<tr>
<td>

**Indexação e Atualização de Consulta (Search Microservice Pool)**
</td>
<td>Coreografia</td>
<td>O microsserviço de Search escuta passivamente o evento ‘OcrCompleted’ publicado na fila pelo serviço de OCR. Sem receber comandos diretos nem conhecer a implementação interna do OCR ou do monólito, o Search consome os metadados extraídos e reindexa autonomamente a estrutura no motor Tantivy. Isso garante evolução independente e isolamento de falhas.</td>
</tr>
<tr>
<td>

**Sincronização e Persistência de Metadados (Anti-Corruption Layer - ACL :left_right_arrow: Banco Legado)**
</td>
<td>Coreografia</td>
<td>A ACL escuta os mesmos eventos emitidos pelos microsserviços ‘OcrCompleted’ para sincronizar e atualizar as tabelas do PostgreSQL no sistema legado. O monólito antigo não comanda os microsserviços modernos, apenas reage aos eventos da fila para manter a integridade do acervo durante a transição do Strangler Fig Pattern.</td>
</tr>
<tr>
<td>

**Consultas Interativas de Pesquisa de Documentos (SPA :left_right_arrow: API Gateway :left_right_arrow: Search API)**
</td>
<td>Orquestração</td>
<td>Quando o usuário realiza uma busca por palavra-chave na interface, a API Gateway orquestra a chamada síncrona REST até a API de consulta do Search Service. A busca interativa exige resposta instantânea de baixa latência em tempo real para renderizar a lista de documentos na tela, não podendo ser tratada por mensageria orientada a eventos.</td>
</tr>
<tr>
<td>

**Borda e Validação de Segurança (API Gateway :left_right_arrow: IAM / IDP)**
</td>
<td>Orquestração</td>
<td>O API Gateway age como o coordenador central. Para solicitações recebidas da UI, como uma consulta no ‘/api/search’, o gateway invoca obrigatoriamente o módulo de IAM/ACL para autenticar o usuário e validar suas permissões globais e por objeto. O fluxo exige resposta imediata e determinística: se o IAM rejeitar, o gateway cancela a chamada instantaneamente antes de acionar o Search.  </td>
</tr>
</table>

---

## Diagrama de interação – Atualização de Legacy

Os diagramas a seguir representam os cenários propostos na atividade. Para o roteamento e a indexação disponíveis na stack consultada, veja a [arquitetura atual](/03-architecture/Architecture-Overview).

![Laboratório 5 · Atualização iniciada no legado](/assets/diagrams/rendered/lab05-legacy-interaction.png)

[Fonte PlantUML](/assets/diagrams/plantuml/lab05-legacy-interaction.puml) · [Imagem original](/uploads/de462e00dfdec7f25dbd771c6b786393/service_interaction_diagram.png)

---

## Diagrama de interação – Atualização de Modern

![Laboratório 5 · Atualização no cenário moderno](/assets/diagrams/rendered/lab05-modern-interaction.png)

[Fonte PlantUML](/assets/diagrams/plantuml/lab05-modern-interaction.puml) · [Imagem original](/uploads/99c70c487969ea0c11d9dc020dfb0c53/service_interaction_diagram_modern.png)
