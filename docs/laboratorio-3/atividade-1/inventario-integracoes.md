# Diagnóstico técnico do OCR no Paperless-ngx

**Atividade:** 1 — Mapeamento de integrações e fronteiras  
**Data da análise:** 18 de outubro de 2026  
**Escopo:** análise estática do código oficial, sem alteração do Paperless-ngx  
**Estado:** diagnóstico concluído; ACL e OCR Mock não implementados

## 1. Resumo executivo

A versão analisada é o **Paperless-ngx v3.2.1**, commit
`7575d6078227ebdb4cf443f263d53ebc7575aa37`. A tag do repositório e os
rótulos OCI da imagem local apontam para o mesmo commit.

O OCR não é acionado diretamente pela view de upload. Os canais de entrada
criam um `ConsumableDocument` e publicam a tarefa Celery `consume_file`. No
worker, `ConsumerPlugin.run()` detecta o MIME type, consulta o
`ParserRegistry`, instancia o parser escolhido e chama `parse()`. Para PDF e
imagens, o caminho local padrão é `RasterisedDocumentParser`, que encapsula
OCRmyPDF/Tesseract. O texto retornado é salvo em `Document.content`, os arquivos
original, de arquivo e thumbnail são gravados no filesystem, e o sinal
`document_consumption_finished` atualiza o índice Tantivy.

A principal conclusão é que a versão analisada já contém uma fronteira oficial
de extensão: **`ParserProtocol` + `ParserRegistry` + entry point
`paperless_ngx.parsers`**. Também existe um `RemoteDocumentParser` nativo, hoje
específico para Azure AI Document Intelligence. Portanto, o ponto de menor
impacto para a futura ACL é um **parser externo instalável**, que implemente o
protocolo, faça a tradução HTTP para o serviço OCR e seja ativado por score e
pelas opções de OCR remoto existentes. Essa opção evita dependência do
microsserviço com modelos Django e evita modificar o núcleo do consumidor.

## 2. Método e limites da análise

### Fontes verificadas

- clone oficial em tag `v3.2.1`, mantido fora do projeto acadêmico em
  `/home/erickpxd/Documentos/codes/Jala/ds5/paperless-ngx-source-v3.2.1`;
- código Python de ingestão, parsers, tarefas, sinais, modelos e busca;
- scripts de inicialização do container e Compose oficial;
- testes existentes dos parsers, registry, consumidor e OCR remoto;
- documentação de desenvolvimento incluída no mesmo commit.

### Convenções

- **Observado:** comportamento sustentado pelo código da versão analisada.
- **Proposto:** decisão ainda não implementada e que precisa de validação por
  PoC.
- **Não verificado:** comportamento que exige execução controlada, carga ou
  falha induzida.

Não foram executados testes de OCR, chamadas externas nem experimentos de
falha. Não foi criada ou instalada nenhuma ACL.

## 3. Versão identificada

| Evidência | Resultado |
|---|---|
| Tag Git | `v3.2.1` |
| Commit da tag | `7575d6078227ebdb4cf443f263d53ebc7575aa37` |
| `src/paperless/version.py` | `__version__ = (3, 2, 1)` |
| `pyproject.toml` | `version = "3.2.1"` |
| Rótulo OCI da imagem local | versão `3.2.1`, revisão `7575d607...` |

Evidências: [`src/paperless/version.py:1-7`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/version.py#L1-L7) e
[`pyproject.toml:1-5`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/pyproject.toml#L1-L5).

## 4. Visão geral da arquitetura encontrada

### 4.1 Estrutura relevante do repositório

| Área | Responsabilidade observada |
|---|---|
| `src/documents/` | domínio de documentos, API, consumidor, tarefas, sinais, workflows e busca |
| `src/paperless/parsers/` | contrato, registry e implementações de parser, inclusive OCR local e remoto |
| `src/paperless/settings/` | configuração de diretórios, OCR, Celery, broker e busca |
| `src/paperless_mail/` | ingestão de anexos e mensagens por regras de e-mail |
| `docker/rootfs/.../svc-*` | processos web, worker Celery, scheduler e observador da pasta de consumo |
| `docker/compose/` | topologia de execução com aplicação, broker e banco |

### 4.2 Contêineres e processos

O Compose oficial usa três serviços: `webserver`, PostgreSQL e um broker Valkey
compatível com Redis. Dentro da imagem da aplicação, o supervisor inicia
processos separados para:

- servidor ASGI Granian/Django;
- worker Celery;
- scheduler Celery Beat;
- observador da pasta de consumo.

Evidências:

- [`docker/compose/docker-compose.postgres.yml:27-64`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/docker/compose/docker-compose.postgres.yml#L27-L64);
- [`svc-webserver/run:4-20`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/docker/rootfs/etc/s6-overlay/s6-rc.d/svc-webserver/run#L4-L20);
- [`svc-worker/run:4-10`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/docker/rootfs/etc/s6-overlay/s6-rc.d/svc-worker/run#L4-L10);
- [`svc-consumer/run:5-17`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/docker/rootfs/etc/s6-overlay/s6-rc.d/svc-consumer/run#L5-L17).

### 4.3 Persistência

O estado não está concentrado em um único local:

- PostgreSQL armazena registros e relacionamentos Django;
- `MEDIA_ROOT/documents/originals` armazena originais;
- `MEDIA_ROOT/documents/archive` armazena PDFs de arquivo;
- `MEDIA_ROOT/documents/thumbnails` armazena thumbnails;
- `DATA_DIR/index` contém o índice Tantivy;
- o broker transporta tarefas Celery e resultados temporários.

Evidências: [`settings/__init__.py:64-87`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/settings/__init__.py#L64-L87) e
[`documents/models.py:453-510`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/models.py#L453-L510).

## 5. Componentes envolvidos no OCR

### 5.1 `ParserProtocol`

É o contrato estrutural dos parsers. Define identificação, MIME types, score,
configuração, `parse()`, acesso ao texto/data/arquivo, thumbnail, contagem de
páginas, metadados e ciclo de vida como context manager. Parsers remotos podem
declarar `uses_remote_service = True`.

Evidências:

- [`paperless/parsers/__init__.py:57-117`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/__init__.py#L57-L117);
- [`paperless/parsers/__init__.py:138-169`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/__init__.py#L138-L169);
- [`paperless/parsers/__init__.py:258-404`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/__init__.py#L258-L404).

### 5.2 `ParserRegistry`

Registra parsers internos e descobre pacotes externos pelo entry point
`paperless_ngx.parsers`. A seleção compara MIME type e `score()`. Parsers
externos são avaliados antes dos internos em caso de empate; o parâmetro
`allow_remote=False` exclui qualquer parser marcado como remoto.

Evidências:

- [`paperless/parsers/registry.py:192-210`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/registry.py#L192-L210);
- [`paperless/parsers/registry.py:216-265`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/registry.py#L216-L265);
- [`paperless/parsers/registry.py:332-407`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/registry.py#L332-L407).

### 5.3 `RasterisedDocumentParser`

É o caminho OCR local para PDF e imagens. Possui score `10`, lê `OcrConfig`,
monta os argumentos de OCRmyPDF e chama `ocrmypdf.ocr()`. O texto é obtido do
sidecar quando completo ou extraído do PDF. Há tratamento específico para
documentos digitais, modo sem OCR, PDF assinado/criptografado e fallback com
OCR forçado.

Evidências:

- [`paperless/parsers/tesseract.py:66-153`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/tesseract.py#L66-L153);
- [`paperless/parsers/tesseract.py:235-382`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/tesseract.py#L235-L382);
- [`paperless/parsers/tesseract.py:493-659`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/tesseract.py#L493-L659).

Dependências diretas observadas: OCRmyPDF, Tesseract, pikepdf, Ghostscript,
ImageMagick, qpdf, poppler e unpaper. As dependências Python estão declaradas no
`pyproject.toml`, e os binários são instalados no Dockerfile.

### 5.4 `RemoteDocumentParser`

Já existe um caminho remoto embutido, mas o engine aceito nessa versão é apenas
`azureai`. Quando configurado, seu score é `20`, superior ao Tesseract. O parser
envia o arquivo ao Azure SDK, aguarda o poller, obtém `result.content` e baixa o
PDF pesquisável para um diretório temporário. A autenticação usa
`AzureKeyCredential`; o código protege o header de API em redirecionamentos e
revalida URLs de saída.

Evidências:

- [`paperless/parsers/remote.py:42-84`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/remote.py#L42-L84);
- [`paperless/parsers/remote.py:87-172`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/remote.py#L87-L172);
- [`paperless/parsers/remote.py:237-304`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/remote.py#L237-L304);
- [`paperless/parsers/remote.py:399-512`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/parsers/remote.py#L399-L512).

### 5.5 Configuração

`OcrConfig` combina configurações persistidas em `ApplicationConfiguration`
com variáveis de ambiente. Inclui idioma, modo, geração do arquivo, DPI,
limpeza, deskew, rotação e argumentos adicionais. `RemoteOCRConfig` faz o mesmo
para engine, chave, endpoint e modo `always` ou `workflow_only`.

Evidências:

- [`paperless/config.py:47-110`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/config.py#L47-L110);
- [`paperless/config.py:199-235`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/config.py#L199-L235);
- [`paperless/settings/__init__.py:922-971`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/settings/__init__.py#L922-L971);
- [`paperless/settings/__init__.py:1194-1208`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/settings/__init__.py#L1194-L1208).

## 6. Fluxo real de processamento

### 6.1 Entrada e enfileiramento

Há três origens principais observadas:

1. **Web UI/API:** `PostDocumentView.post()` autentica e autoriza, valida o
   multipart, grava os bytes em `SCRATCH_DIR`, cria `ConsumableDocument` e
   publica `consume_file.apply_async()`.
2. **Pasta de consumo:** `document_consumer._consume_file()` observa o
   filesystem, cria `ConsumableDocument` e publica a mesma tarefa.
3. **E-mail:** `MailAccountHandler` grava anexos ou `.eml` em diretório
   temporário e cria signatures Celery de `consume_file`.

Evidências:

- [`documents/views.py:3431-3511`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/views.py#L3431-L3511);
- [`document_consumer.py:321-374`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/management/commands/document_consumer.py#L321-L374);
- [`paperless_mail/mail.py:1046-1104`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless_mail/mail.py#L1046-L1104);
- [`documents/data_models.py:153-190`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/data_models.py#L153-L190).

### 6.2 Tarefa e plugins

`consume_file` é uma `shared_task` Celery. Ela executa uma sequência de plugins,
entre eles preflight, ASN, collation, barcode, workflow e, por fim,
`ConsumerPlugin`. Cada plugin pode alterar `DocumentMetadataOverrides`, parar a
tarefa ou rejeitar duplicata.

Evidência: [`documents/tasks.py:181-278`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/tasks.py#L181-L278).

### 6.3 Seleção e chamada do OCR

No `ConsumerPlugin`:

1. o arquivo é copiado para um diretório temporário;
2. `python-magic` detecta o MIME type;
3. workflows já podem ter definido `metadata.remote_ocr`;
4. `get_parser_for_file(..., allow_remote=...)` seleciona o parser;
5. o consumer emite `document_consumption_started`;
6. instancia e configura o parser;
7. calcula `produce_archive`;
8. chama `parser.parse(path, mime_type, produce_archive=...)`;
9. obtém thumbnail, texto, data, arquivo e número de páginas.

Evidência: [`documents/consumer.py:401-563`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/consumer.py#L401-L563).

### 6.4 Armazenamento

Dentro de uma transação Django, `_store()` cria `Document` com `content=text`,
MIME type, checksum, datas, páginas e nome original. Depois, sob `MEDIA_LOCK`, o
consumer grava original, thumbnail e eventual arquivo PDF em seus diretórios
definitivos, calcula o checksum do arquivo e salva o modelo.

Evidências:

- [`documents/consumer.py:594-752`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/consumer.py#L594-L752);
- [`documents/consumer.py:839-899`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/consumer.py#L839-L899);
- [`documents/models.py:158-295`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/models.py#L158-L295).

### 6.5 Sinais e indexação

Antes de copiar os arquivos definitivos, o consumer emite
`document_consumption_finished`. `DocumentsConfig.ready()` conecta handlers de
metadados, workflows, índice comum e índice LLM. `add_to_index()` usa
`get_backend().add_or_update(document)`. O backend normaliza e adiciona ao
Tantivy título, conteúdo efetivo, correspondente, tipo, caminho, tags, notas,
campos customizados, datas, permissões e outros campos.

Evidências:

- [`documents/apps.py:10-35`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/apps.py#L10-L35);
- [`documents/signals/handlers.py:795-819`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/signals/handlers.py#L795-L819);
- [`documents/search/_backend.py:499-676`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/search/_backend.py#L499-L676);
- [`documents/search/_fields.py:17-42`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/search/_fields.py#L17-L42).

Se o lock do índice se esgota, o backend agenda `index_document` para retry
assíncrono. Evidência: [`documents/search/_backend.py:678-705`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/search/_backend.py#L678-L705).

### 6.6 Busca

`UnifiedSearchViewSet` recebe `text`, `title_search` ou `query`, executa
`TantivyBackend.search_ids()`, cruza os IDs com o queryset ORM visível e gera
highlights para a página. O backend adiciona o filtro de permissão antes de
consultar o índice.

Evidências:

- [`documents/views.py:2459-2508`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/views.py#L2459-L2508);
- [`documents/views.py:2607-2649`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/views.py#L2607-L2649);
- [`documents/search/_backend.py:884-946`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/documents/search/_backend.py#L884-L946).

## 7. Diagrama de sequência observado

O fluxo técnico detalhado tem uma única fonte em
[`diagrams/ocr-sequence-current.md`](../diagrams/ocr-sequence-current.md).
Esse arquivo contém a sequência observada no código, as variações dos canais
de entrada e o limite proposto para a ACL.

Observação: para pasta e e-mail, apenas o participante inicial muda; todos os
canais convergem em `consume_file`.

## 8. Inventário dos pontos de integração

| Chamador | Receptor | Gatilho | Tipo | Dados principais | Efeitos colaterais | Evidência |
|---|---|---|---|---|---|---|
| `PostDocumentView.post` | scratch filesystem | upload autenticado | arquivo local | bytes e nome sanitizado | cria diretório/arquivo temporário | `views.py:3431-3476` |
| `PostDocumentView.post` | `consume_file` | após validação | Celery/broker | `ConsumableDocument`, `DocumentMetadataOverrides`, headers | cria mensagem e task id | `views.py:3478-3511` |
| `document_consumer._consume_file` | `consume_file` | arquivo detectado | Celery/broker | caminho absoluto e tags de subdiretório | agenda consumo | `document_consumer.py:321-374` |
| `MailAccountHandler` | `consume_file` | regra de e-mail correspondente | Celery signature | arquivo temporário, mailrule e overrides | agenda um ou mais consumos | `paperless_mail/mail.py:1046-1104` |
| `consume_file` | plugins de consumo | worker recebe tarefa | chamada interna | input, overrides, status e temp dir | workflow, barcode, ASN, parsing e persistência | `tasks.py:181-278` |
| `WorkflowTriggerPlugin` | overrides | workflow de consumo | chamada/sinal funcional | `remote_ocr`, metadados e permissões | altera roteamento e metadados | `consumer.py:67-87`; `handlers.py:977-987` |
| `ConsumerPlugin` | `ParserRegistry` | MIME detectado | chamada interna | MIME, nome, path, `allow_remote` | seleciona implementação | `consumer.py:456-485` |
| `ParserRegistry` | parsers externos/internos | resolução | plugin/entry point | MIME, arquivo e score | escolhe maior score | `registry.py:332-407` |
| `ConsumerPlugin` | parser escolhido | processamento | interface Python | path local, MIME, `produce_archive` | OCR, arquivo temporário e texto | `consumer.py:497-563` |
| `RasterisedDocumentParser` | OCRmyPDF/Tesseract | parser local escolhido | biblioteca/subprocessos indiretos | path e opções OCR | CPU, temporários, texto e PDF pesquisável | `tesseract.py:493-659` |
| `RemoteDocumentParser` | Azure AI | parser remoto escolhido | HTTPS via SDK | bytes do arquivo, modelo `prebuilt-read` | tráfego externo, polling, texto e PDF | `remote.py:435-512` |
| `ConsumerPlugin._store` | ORM/PostgreSQL | parsing concluído | ORM | texto, MIME, checksum, datas, páginas | cria `Document` e relações | `consumer.py:839-899` |
| `ConsumerPlugin` | media filesystem | transação de persistência | filesystem + lock | original, thumbnail e archive | grava arquivos definitivos | `consumer.py:683-752` |
| `ConsumerPlugin` | `document_consumption_finished` | registro criado | Django Signal | `Document`, classifier e arquivo original | matching, workflows e indexação | `consumer.py:669-681`; `apps.py:24-32` |
| `add_to_index` | Tantivy backend | sinal pós-consumo | chamada interna/filesystem | documento e conteúdo efetivo | atualiza índice | `handlers.py:795-803` |
| `UnifiedSearchViewSet` | Tantivy + ORM | consulta do usuário | chamada interna | query, usuário, ordenação e filtros | IDs, highlights e resultados autorizados | `views.py:2607-2649` |

## 9. Fronteiras e dependências

| Artefato | Módulo | Dependências | Tipo de limite | Impacto de alteração | Esforço estimado | Observações sobre a extração |
|---|---|---|---|---|---|---|
| `PostDocumentView` | `documents.views` | DRF, filesystem, Celery | entrada HTTP | alto | alto | não é um bom corte: mistura autenticação, upload e metadados |
| `document_consumer` | management command | watchfiles, filesystem, Celery | entrada por pasta | médio | médio | interceptar aqui não cobre API/e-mail |
| `consume_file` | `documents.tasks` | Celery, plugins, Django | orquestração assíncrona | muito alto | alto | contrato amplo e serialização signed-pickle; preservar |
| `ConsumerPlugin.run` | `documents.consumer` | registry, ORM, filesystem, sinais | orquestração de domínio | muito alto | alto | ponto central, porém uma mudança afeta todos os formatos |
| `ParserProtocol` | `paperless.parsers` | tipos e `ParseError` | porta interna estável | baixo | baixo/médio | melhor contrato para a ACL; já modela texto/arquivo/thumbnail |
| `ParserRegistry` | `paperless.parsers.registry` | entry points e score | descoberta/roteamento | baixo | baixo | permite Strangler sem editar o core; feature flag pode entrar no `score()` |
| `RasterisedDocumentParser` | `paperless.parsers.tesseract` | OCRmyPDF, Tesseract, config, temp files | adaptador OCR legado | alto | médio/alto | deve permanecer como fallback inicial |
| `RemoteDocumentParser` | `paperless.parsers.remote` | Azure SDK, config, HTTPS | adaptador remoto específico | médio | médio | prova que a fronteira remota é viável, mas não é genérica |
| `OcrConfig` | `paperless.config` | `ApplicationConfiguration`, env | configuração | médio | médio | a ACL precisa traduzir opções, sem expor modelos Django ao serviço |
| `Document` | `documents.models` | ORM e filesystem paths | persistência de domínio | muito alto | alto | microsserviço não deve acessar esse modelo nem o banco |
| `document_consumption_finished` | `documents.signals` | handlers de matching/workflow/index | eventos internos síncronos | alto | médio | manter após a ACL para preservar efeitos existentes |
| `TantivyBackend` | `documents.search` | índice em arquivo, permissões, ORM | projeção de busca | alto | alto | não pertence ao OCR extraído; recebe texto já persistido |
| broker Celery | `paperless.celery/settings` | Redis/Valkey, signed-pickle | mensageria interna | alto | alto | não expor o formato Celery atual como contrato do novo serviço |
| media/scratch dirs | settings + consumer | filesystem e locks | arquivos | alto | médio | ACL deve usar temporários e preservar ownership, integridade e limpeza |

Escala de esforço: estimativa relativa baseada na superfície de acoplamento;
deve ser recalibrada após a PoC.

## 10. Dependências diretas e indiretas

### Diretas do OCR local

- `RasterisedDocumentParser` e `ParserProtocol`;
- `OcrConfig` e configurações Django;
- OCRmyPDF e Tesseract;
- filesystem temporário (`SCRATCH_DIR`);
- ferramentas PDF/imagem: pikepdf, Ghostscript, poppler, ImageMagick, qpdf e
  unpaper;
- CPU, memória e `THREADS_PER_WORKER`.

### Indiretas do pipeline

- Celery e broker Redis-compatible;
- `ConsumableDocument` e `DocumentMetadataOverrides`;
- workflows que ativam `remote_ocr`;
- PostgreSQL e modelo `Document`;
- Django Signals e matching/classifier;
- volumes de mídia e locks de arquivo;
- Tantivy e filtros de permissão;
- WebSocket/progresso e `PaperlessTask` para observabilidade.

### Contratos de dados já existentes

- **Entrada do task:** `ConsumableDocument` contém origem, path, documento raiz
  opcional e mail rule; `DocumentMetadataOverrides` contém metadados e flag
  `remote_ocr`.
- **Entrada do parser:** `Path`, MIME type, `produce_archive` e `ParserContext`.
- **Saída do parser:** texto, data opcional, archive path opcional, thumbnail e
  page count.
- **Persistência:** `Document.content` é o texto usado primariamente na busca;
  original/archive ficam no filesystem e seus nomes/checksums ficam no banco.

## 11. Possíveis pontos de interceptação

### Opção A — parser externo via entry point — recomendada

Criar um pacote Python separado que implemente `ParserProtocol`, declare
`uses_remote_service = True`, traduza a chamada para o contrato da ACL e se
registre em `paperless_ngx.parsers`.

**Vantagens:**

- nenhuma mudança obrigatória no core do Paperless-ngx;
- cobre API, pasta, e-mail e reprocessamento porque todos convergem no registry;
- reutiliza o roteamento `allow_remote`, workflows e score;
- mantém persistência, sinais e indexação no monolito;
- rollback operacional por desabilitar/desinstalar o pacote ou fazer `score()`
  retornar `None`;
- Tesseract continua disponível.

**Limitações/riscos:**

- parser externo não possui suporte oficial dos mantenedores;
- deve implementar todo o `ParserProtocol`, inclusive thumbnail e metadados;
- o pacote roda no processo Celery do monolito e ainda conhece tipos utilitários
  do Paperless, embora o microsserviço permaneça independente;
- a seleção por score precisa evitar conflito com o parser Azure de score `20`;
- instalação em Docker requer imagem derivada ou inicialização controlada.

### Opção B — generalizar `RemoteDocumentParser`

Adicionar um novo engine ao parser remoto embutido.

**Avaliação:** médio impacto. Reutiliza a configuração atual, mas altera núcleo,
enum, serializer, UI/config e testes. Também acopla a ACL ao ciclo de releases do
upstream.

### Opção C — interceptar `ConsumerPlugin` antes de `parse()`

Adicionar uma condição no consumer que chama a ACL ou o parser legado.

**Avaliação:** alto impacto. É explícito, porém duplica a responsabilidade já
oferecida pelo registry e aumenta o risco em todos os canais de ingestão.

### Opção D — criar uma tarefa Celery OCR separada

Dividir `consume_file` em tarefas encadeadas e transportar o resultado pela
fila.

**Avaliação:** impacto muito alto. Exige rever lifetime dos arquivos temporários,
serialização, idempotência, transações, progresso e tratamento de falhas. Não é
adequado para a primeira PoC.

### Decisão inicial

**Proposto:** usar a Opção A. O ponto de interceptação é
`ParserRegistry.get_parser_for_file()`, sem alterá-lo: o novo parser participa da
resolução por entry point e encapsula a ACL. O ponto de integração efetivo do
monolito permanece a chamada real `ConsumerPlugin -> ParserProtocol.parse()`.

## 12. Proposta inicial da ACL

### Responsabilidades

O adaptador instalado junto ao Paperless deverá:

1. receber `document_path`, `mime_type`, `produce_archive` e contexto;
2. gerar um correlation/request id;
3. montar um DTO independente, sem objetos Django;
4. transmitir o arquivo por HTTP com autenticação de serviço;
5. aplicar timeout total e por conexão;
6. validar status, content type, tamanho e schema da resposta;
7. materializar texto e eventual PDF em seu diretório temporário;
8. devolver o resultado pelos métodos do `ParserProtocol`;
9. converter falhas em `ParseError` categorizado;
10. executar fallback legado conforme a política da fase.

O OCR Mock deverá conhecer apenas seu contrato HTTP. Não deverá importar
`documents.models`, consultar PostgreSQL, acessar volumes do monolito nem
receber paths locais que só existem dentro do container do Paperless.

### Contrato mínimo a detalhar na Atividade 3

**Requisição candidata:** multipart HTTPS com arquivo binário e JSON de opções:

- `request_id`/idempotency key;
- MIME type;
- idioma;
- solicitação de PDF pesquisável;
- limites aceitos de páginas/tamanho;
- versão do contrato.

**Resposta candidata:** envelope versionado contendo:

- request id;
- status;
- texto extraído;
- page count opcional;
- referência ou parte binária do PDF pesquisável, se solicitado;
- warnings e metadados técnicos não sensíveis;
- versão do contrato.

Esta forma ainda é uma proposta. A PoC deverá comparar resposta JSON com base64,
resposta multipart e job assíncrono; documentos grandes tornam base64 uma opção
de maior custo de memória.

### Autenticação proposta

Para a PoC local, token de serviço em secret/env, nunca no Compose versionado.
Para ambientes posteriores, avaliar mTLS ou token de curta duração. Logs não
devem registrar credenciais, bytes do documento ou texto OCR completo.

## 13. Plano inicial Strangler Fig

| Fase | Roteamento | Entrega | Critério para avançar | Rollback |
|---|---|---|---|---|
| 0 — baseline | 100% Tesseract legado | corpus controlado, métricas e checksums | baseline reproduzível | não aplicável |
| 1 — ACL + mock | apenas documentos sintéticos marcados por workflow | chamada real `ConsumerPlugin -> parser ACL -> mock` | testes de contrato e integração passam | parser ACL retorna `None` no score/desinstalação |
| 2 — shadow | legado continua autoritativo; ACL processa cópia sem persistir resultado | comparação de texto, páginas, tempo e erros | divergência dentro dos limites definidos | desligar shadow flag |
| 3 — canário | pequena coorte por workflow/MIME/tag | resultado ACL passa a ser autoritativo para a coorte | SLO, qualidade e ausência de perda | roteamento volta ao parser legado |
| 4 — expansão | percentuais/coortes crescentes | dashboards, alertas e auditoria | estabilidade por janela acordada | redução imediata do percentual |
| 5 — consolidação | ACL padrão; legado ainda disponível | documentação e operação estabilizadas | aceite do grupo e plano de contingência testado | feature flag global para legado |

### Mecanismos de roteamento

- `uses_remote_service=True` para respeitar `allow_remote`;
- workflow de consumo que define `remote_ocr=True` para coortes explícitas;
- `score()` condicionado a feature flag, MIME type e saúde/configuração;
- score planejado para não colidir de forma ambígua com Azure (`20`) e
  Tesseract (`10`);
- fallback local por erro elegível, com limite para evitar duplicidade ou loops;
- idempotency key por tarefa/documento para retries HTTP.

### Métricas de validação

- taxa de sucesso/erro/timeout por caminho;
- latência p50, p95 e p99;
- tamanho, páginas e MIME type;
- caracteres extraídos e percentual de texto vazio;
- similaridade entre texto legado e novo em shadow mode;
- presença, tamanho e checksum do PDF de arquivo;
- documentos indexados e recuperáveis por consultas de referência;
- tamanho da fila, retries e tempo total de consumo;
- uso de CPU/memória no monolito e no serviço;
- quantidade de fallbacks e motivo categorizado.

## 14. Riscos técnicos iniciais

| Risco | Evidência/causa | Consequência | Mitigação inicial |
|---|---|---|---|
| vida útil do arquivo temporário | paths existem durante a tarefa/context manager | serviço não pode receber path local | transmitir bytes/stream; copiar resultados antes do cleanup |
| documentos grandes | upload e resposta podem ocupar memória | OOM ou timeout | streaming, limites, backpressure e teste de carga |
| semântica `produce_archive` | consumer decide antes de `parse()` | arquivo ausente ou desnecessário | contrato explícito e testes por modo/MIME |
| divergência de texto | motores/versões diferem | busca e matching mudam | shadow comparison com corpus representativo |
| fallback duplicado | retries e timeout ambíguo | processamento repetido e custo | idempotency key e política de erro definida |
| indisponibilidade de rede | OCR deixa de ser local | fila cresce | timeout curto, circuit breaker e fallback controlado |
| autenticação/segredos | documentos deixam o processo | vazamento de conteúdo/chave | secret management, TLS, logs redigidos e least privilege |
| SSRF/redirecionamento | endpoint configurável | acesso indevido à rede | preservar validação de URL observada no parser remoto |
| conflito de score | Tesseract=10, Azure=20, externos têm precedência no empate | parser inesperado | score documentado e testes de seleção |
| plugin não suportado oficialmente | documentação upstream | suporte operacional fica com o grupo | pacote pequeno, testes e procedimento de desativação |
| acoplamento a configuração Django | `OcrConfig` lê DB/env | DTO pode vazar domínio | mapper na ACL; serviço recebe apenas valores necessários |
| ordenação persistência/indexação | sinais ocorrem dentro do fluxo transacional | índice/arquivo pode divergir em falha | testes de integração e reconciliação/reindexação |
| versão de documentos | busca usa conteúdo efetivo da versão mais recente | resultado antigo pode ser indexado | testes específicos de atualização de versão |

## 15. Evidências de testes já existentes

O repositório contém testes que podem ser reutilizados como base, mas **não
foram executados nesta análise**:

- conformidade estrutural com `ParserProtocol` em
  [`test_registry.py:29-177`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/tests/test_registry.py#L29-L177);
- score e contrato do parser remoto em
  [`test_remote_parser.py:105-266`](https://github.com/paperless-ngx/paperless-ngx/blob/7575d6078227ebdb4cf443f263d53ebc7575aa37/src/paperless/tests/parsers/test_remote_parser.py#L105-L266);
- seleção remota pelo consumer em `src/documents/tests/test_consumer.py`;
- workflow que ativa OCR remoto em `src/documents/tests/test_workflows.py`;
- atualização e retry do índice em `src/documents/tests/search/` e
  `src/documents/tests/test_tasks.py`.

## 16. Próximas tarefas recomendadas

1. Revisar este diagnóstico com o grupo e congelar a versão-alvo.
2. Selecionar um corpus sintético pequeno: PDF digital, PDF escaneado, imagem,
   documento sem texto, multipágina e arquivo inválido.
3. Registrar a baseline do parser Tesseract para esse corpus.
4. Elaborar ADR para adoção do plugin externo como porta da ACL.
5. Definir o contrato HTTP e produzir OpenAPI antes de codificar.
6. Definir matriz de erros: retryable, fallback, falha definitiva e entrada
   inválida.
7. Definir autenticação, limites de tamanho, timeouts e idempotência.
8. Projetar testes de contrato do adapter e do mock.
9. Na Atividade 2, implementar primeiro o OCR Mock e o parser ACL em pacote
   separado, sem alterar o core.
10. Demonstrar com evidência uma chamada real iniciada por `consume_file`; só
    então declarar a PoC integrada.

## 17. Conclusão

O OCR está acoplado ao pipeline de consumo por um contrato de parser, e não por
acesso direto da view ou da busca ao Tesseract. A arquitetura atual já oferece
o seam necessário para o Strangler Fig. O parser externo é o corte de menor
impacto porque preserva fila, workflows, ORM, filesystem, sinais e Tantivy, ao
mesmo tempo que move somente a capacidade de OCR para trás de uma ACL.

Nenhuma implementação foi iniciada. A próxima decisão deve ser a aprovação do
ponto de interceptação e do contrato antes da construção da PoC.

