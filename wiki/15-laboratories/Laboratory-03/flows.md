---
title: "Mapeamento inicial dos fluxos"
---

Os fluxos abaixo são modelos funcionais resumidos para orientar observação e
testes. Eles não afirmam uma sequência interna de funções ou tabelas; cada etapa
deve ser confrontada com logs, interface, API e documentação da versão
utilizada. O fluxo técnico detalhado do OCR está no
[diagnóstico da Atividade 1](atividade-1/inventario-integracoes), com seu
[diagrama de sequência](diagrams/ocr-sequence-current) mantido
separadamente.

## Upload

**Usuário → Login → Upload → Processamento → OCR → Indexação → Documento disponível**

1. **Usuário:** inicia a interação com a aplicação.
2. **Login:** estabelece uma sessão autenticada e o contexto de permissões.
3. **Upload:** envia um arquivo pela interface. Outros canais de consumo devem ser testados separadamente.
4. **Processamento:** o arquivo é validado e encaminhado como tarefa assíncrona.
5. **OCR:** quando aplicável, o conteúdo visual é reconhecido e convertido em texto.
6. **Indexação:** conteúdo e campos pesquisáveis são incorporados ao índice.
7. **Documento disponível:** o registro pode ser visualizado, organizado e recuperado, conforme permissões.

Critérios de observação: formatos aceitos, estados da tarefa, tempo total, tratamento de duplicatas/erros, arquivo original, conteúdo extraído e visibilidade final. Consulte o [diagrama de upload](diagrams/upload-flow).

## OCR

**Documento → Fila/processamento → OCR → Extração de texto → Metadados → Indexação → Documento pesquisável**

1. **Documento:** arquivo recebido por um canal de consumo.
2. **Fila/processamento:** a tarefa é entregue ao processamento assíncrono pelo broker.
3. **OCR:** as páginas que exigem reconhecimento são processadas com idioma e configuração definidos.
4. **Extração de texto:** o conteúdo textual resultante passa a integrar o documento.
5. **Metadados:** dados detectados, fornecidos ou aplicados por regras podem compor o registro; cada origem deve ser distinguida no teste.
6. **Indexação:** texto e campos relevantes são preparados para recuperação.
7. **Documento pesquisável:** consultas compatíveis passam a localizar o documento.

Critérios de observação: idioma, legibilidade, rotação, páginas, acurácia da extração, falhas parciais, reprocessamento e diferença entre texto extraído e metadados. Consulte o [diagrama funcional resumido de OCR](diagrams/ocr-flow). Para componentes e chamadas internas, consulte o [diagrama técnico de sequência](diagrams/ocr-sequence-current).

## Search

**Usuário → Campo de busca → Consulta → Índice → Resultados → Documento**

1. **Usuário:** opera dentro de um conjunto de permissões.
2. **Campo de busca:** recebe termos, filtros ou sintaxe avançada.
3. **Consulta:** a aplicação interpreta a entrada e os campos solicitados.
4. **Índice:** o mecanismo avalia o conteúdo e os metadados indexados.
5. **Resultados:** itens compatíveis são apresentados com ordenação/relevância e restrições de acesso.
6. **Documento:** o usuário abre um resultado se possuir a permissão necessária.

Critérios de observação: busca por texto de OCR, título, tag, tipo e correspondente; acentos; combinações; ordenação; ausência de resultado; e isolamento entre perfis. Consulte o [diagrama de busca](diagrams/search-flow).

![Busca pelo conteúdo produzido pelo OCR Mock](/assets/screenshots/laboratorio-3/04-search-result.png)

*Figura — Busca real pelo marcador `OCR Mock deterministic result`. Os quatro
resultados são documentos sintéticos da PoC.*

## Autenticação

**Usuário → Login → Validação → Autenticação → Grupos/Permissões → Acesso ao recurso**

1. **Usuário:** apresenta sua identidade por um mecanismo habilitado.
2. **Login:** coleta as credenciais ou inicia o fluxo do provedor configurado.
3. **Validação:** a aplicação ou o provedor verifica os dados apresentados.
4. **Autenticação:** uma sessão ou credencial de API representa a identidade validada.
5. **Grupos/Permissões:** o sistema determina permissões globais e por objeto, inclusive as herdadas de grupos.
6. **Acesso ao recurso:** a operação é autorizada ou negada para o recurso solicitado.

Autenticação confirma identidade; autorização decide o que essa identidade pode fazer. Os testes devem cobrir login válido/inválido, sessão, logout, usuário comum, grupo, superusuário e tentativa de acessar objeto sem permissão. Consulte o [diagrama de autenticação](diagrams/authentication-flow).

