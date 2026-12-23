---
title: "Análise inicial do sistema legado"
---

## Escopo e abordagem

O Paperless-ngx é tratado neste laboratório como o sistema legado a ser compreendido antes de qualquer proposta de migração. Esta análise inicial descreve capacidades confirmadas pela documentação oficial; detalhes de implementação e hipóteses de transformação devem ser validados por experimentos, API, exportações e documentação da versão efetivamente implantada.

## Visão funcional

### Gerenciamento de documentos

O sistema mantém um arquivo digital pesquisável. A interface web permite visualizar documentos, editar dados em lote e administrar propriedades como título, data de criação, tags, tipo de documento, correspondente, caminho de armazenamento e campos personalizados. O arquivo original e uma versão arquivada podem fazer parte do acervo, conforme o formato e a configuração de consumo.

### Upload e consumo de documentos

Documentos podem entrar pela interface web, pela API, pela pasta de consumo monitorada e por recursos adicionais configuráveis, como e-mail. O consumo é um pipeline: recebe o arquivo, valida-o, processa seu conteúdo, aplica OCR quando necessário, associa metadados e torna o documento disponível.

### OCR

O reconhecimento óptico de caracteres transforma o conteúdo visual de documentos em texto pesquisável. A imagem oficial fornece as ferramentas usadas nesse processo, e idioma e comportamento podem ser configurados. A qualidade depende do arquivo, do idioma instalado e dos parâmetros adotados; portanto, deve ser medida com documentos representativos.

### Indexação

O texto extraído e os campos relevantes alimentam o mecanismo de busca. A documentação atual descreve resultados de pesquisa de documentos apoiados por um índice Tantivy. Para a migração, a versão em uso deve ser registrada e o índice deve ser considerado derivável, nunca o único repositório do conteúdo.

### Busca

A busca de documentos considera texto e metadados, incluindo título, conteúdo, correspondente, tipo e tags. Há filtros e sintaxe avançada. Os resultados são limitados pelas permissões do usuário, algo essencial para testes de equivalência funcional.

### Autenticação

O acesso pela interface pode usar sessão. A API documenta autenticação básica, sessão, token e opções condicionadas à configuração, como Remote User e OIDC. O método habilitado no laboratório e qualquer integração externa devem ser inventariados separadamente.

### Usuários

Usuários representam identidades que acessam a interface e a API. Novos usuários não recebem automaticamente permissões globais além das herdadas de seus grupos. Superusuários têm acesso amplo, por isso não devem representar o perfil comum nos testes.

### Grupos

Grupos reúnem usuários e permitem atribuir permissões de maneira coletiva. A participação em um grupo faz o usuário herdar as permissões associadas. Uma futura migração precisa preservar tanto os grupos quanto suas associações e concessões.

### Permissões

O Paperless-ngx diferencia permissões globais, que controlam áreas e operações da aplicação, e permissões por objeto, que controlam a visibilidade ou edição de instâncias específicas. Objetos podem ter proprietário e permissões de visualização/edição concedidas a usuários ou grupos. As permissões de um metadado relacionado, como uma tag, não são automaticamente as permissões dos documentos que usam esse metadado.

### API REST

A API REST possui documentação navegável em `/api/schema/view/` na instância. Ela expõe recursos para integração e inclui endpoints de documentos, busca e autenticação. A cobertura exata, paginação, filtros, permissões e formatos devem ser verificados contra o schema da versão implantada antes de projetar extrações.

### Banco de dados

O sistema suporta PostgreSQL, recomendado pela documentação para novas instalações. Neste laboratório, ele guarda os dados persistentes da aplicação e seus relacionamentos, enquanto arquivos e outros dados persistentes também ocupam volumes próprios. O acesso direto às tabelas não deve ser assumido como contrato estável: API e ferramentas oficiais de exportação devem ser avaliadas primeiro.

### Processamento em background

O consumo e outras tarefas são processados de forma assíncrona. A aplicação utiliza trabalhadores, agendamento e um broker compatível com o protocolo Redis; neste Compose, o broker é Valkey. Falhas do broker ou dos trabalhadores podem deixar tarefas pendentes mesmo que a interface web esteja acessível, logo logs e estado da fila fazem parte da observação operacional.

## Pontos críticos para futura migração

Antes de definir ferramenta ou sequência de migração, o grupo deve produzir um inventário verificável dos seguintes elementos:

- **Documentos originais:** preservar bytes, formato, nome, integridade e vínculo com o registro lógico; comparar checksums quando disponíveis.
- **Conteúdo extraído por OCR:** decidir se será migrado, reprocessado ou usado para validar o destino; medir divergências em amostras.
- **Títulos:** preservar valores, normalização, caracteres e regras de geração automática.
- **Datas:** distinguir data de criação do documento, inclusão no sistema e outras datas relevantes, mantendo fuso e precisão.
- **Tags:** preservar nomes, relações e associações muitos-para-muitos; considerar hierarquias se usadas na versão analisada.
- **Tipos de documentos:** manter catálogo, regras relevantes e associação com cada documento.
- **Correspondentes:** manter catálogo, metadados e vínculos com documentos.
- **Usuários:** mapear identidade, estado, atributos necessários e estratégia segura para credenciais; senhas não devem ser copiadas sem suporte explícito e análise de segurança.
- **Grupos:** preservar composição e finalidade de cada grupo.
- **Permissões:** mapear permissões globais, propriedade e permissões por objeto para usuários e grupos.
- **Relacionamentos entre entidades:** registrar chaves e cardinalidades observadas por API/exportação, evitando inferências baseadas apenas na interface.
- **Dados para reconstruir a busca:** garantir arquivos, texto extraído e campos pesquisáveis suficientes para reconstruir e validar o índice no destino.

Também são necessários contagens antes/depois, amostras com casos extremos, estratégia de backup, janela de mudança, registro de erros e plano de reversão. O índice de busca deve ser reconstruído e comparado por consultas representativas, respeitando as permissões de cada perfil.

## Referências oficiais

- [Uso e conceitos](https://docs.paperless-ngx.com/usage/)
- [API REST](https://docs.paperless-ngx.com/api/)
- [Configuração](https://docs.paperless-ngx.com/configuration/)
- [Solução de problemas](https://docs.paperless-ngx.com/troubleshooting/)

