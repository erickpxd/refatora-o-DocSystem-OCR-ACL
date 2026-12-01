---
title: "Plano de validação, monitoramento e rollback"
---

## 1. Princípios

- preservar sempre o documento original;
- separar métricas do caminho legado, shadow e externo autoritativo;
- usar `request_id`, task id, document id e versão do contrato para correlação,
  sem registrar conteúdo OCR completo ou credenciais;
- não repetir automaticamente uma operação ambígua antes de existir
  idempotência persistida;
- interromper a expansão quando um guardrail falhar;
- tratar desativação da rota e recuperação de dados como operações distintas.

## 2. Métricas obrigatórias

| Métrica | Definição | Dimensões mínimas | Fonte planejada |
|---|---|---|---|
| taxa de sucesso | respostas válidas e consumo concluído / tentativas | caminho, MIME, coorte, versão | ACL, Celery e Paperless |
| taxa de erro | falhas / tentativas, por categoria | timeout, auth, contrato, OCR, persistência | ACL e tarefa |
| latência p50/p95/p99 | duração do OCR e do consumo completo | caminho, tamanho, páginas, MIME | histogramas |
| disponibilidade OCR | probes válidos e requisições atendidas | instância/versão | readiness e chamadas reais |
| timeouts | quantidade e percentual | conexão/leitura/total | cliente ACL |
| retries | tentativas adicionais por chave idempotente | causa e resultado | ACL/serviço futuro |
| divergência de texto | similaridade e campos críticos divergentes | corpus, idioma, tipo | comparação shadow |
| integridade de PDF | PDF válido, abre, tamanho e checksum | origem, serviço, coorte | validador de artefato |
| documentos indexados | sucessos OCR recuperáveis no índice | coorte e atraso | PostgreSQL/Tantivy |
| fila Celery | profundidade, idade da tarefa mais antiga e duração | fila/worker | broker e Celery |
| CPU e memória | uso e saturação | monolito e OCR | runtime de contêiner |
| fallbacks | quantidade e motivo | pré-envio, explícito, manual | roteador/operador |

Também devem ser observados tamanho do upload/resposta, número de páginas,
texto vazio, archive ausente, reprocessamentos e falhas de limpeza temporária.

## 3. SLOs iniciais propostos

Os valores abaixo são **metas provisórias para validação**, não resultados
medidos. Devem ser recalibrados depois da baseline do legado e do benchmark com
corpus representativo.

| Indicador | Meta inicial proposta | Guardrail |
|---|---:|---|
| sucesso do OCR externo em documentos elegíveis | ≥ 99,0% | pausar expansão abaixo da meta |
| disponibilidade durante a janela do piloto | ≥ 99,5% | voltar ao legado se indisponibilidade persistir |
| timeouts | ≤ 0,5% | investigar antes de aumentar coorte |
| latência p95 | ≤ 120% da baseline legado por classe | pausar expansão |
| latência p99 | ≤ 130% da baseline legado por classe | pausar e dimensionar |
| similaridade de texto no corpus | ≥ 95% por método aprovado | revisão humana para campos críticos |
| PDFs retornados íntegros | 100% | bloquear resposta inválida |
| sucessos persistidos e indexados | 100% em até 60 s | reconciliar antes de avançar |
| idade p95 da fila | ≤ 2× baseline legado | reduzir tráfego externo |
| fallback no canário | ≤ 1,0% | não ampliar a coorte |
| CPU/memória sustentada | < 80% da capacidade alocada | escalar ou reduzir tráfego |

“Similaridade” precisa de método fixado antes do shadow: normalização de
espaços/Unicode, distância ou métrica por palavra, idioma e conjunto de campos
críticos. Uma pontuação agregada não pode ocultar perda de valores importantes.

## 4. Validação por fase

| Fase | Evidência mínima |
|---|---|
| baseline | corpus versionado, hashes dos originais, saída legado e recursos |
| OCR real em teste | contrato, qualidade, carga, segurança e falhas induzidas |
| shadow | pareamento 1:1, nenhuma escrita do resultado externo e relatório de divergência |
| canário | coorte identificável, dashboard por rota, rollback ensaiado e reconciliação |
| consolidação | janela estável, recuperação testada, custo e aceite formal |

## 5. Classificação de falhas e retry

| Categoria | Exemplo | Retry automático atual | Política planejada |
|---|---|---|---|
| antes do envio | configuração inválida | não | corrigir configuração; nenhuma duplicidade possível |
| rejeição determinística | 401, 413, 415, 422 | não | corrigir causa; não repetir igual |
| indisponibilidade explícita | conexão recusada antes de enviar | não na PoC | retry limitado somente com política idempotente |
| resultado ambíguo | timeout após envio | não | consultar pela chave ou decisão manual |
| resposta inválida | schema/checksum incorreto | não | quarentena, alerta e investigação |
| falha após OCR | persistência/índice | responsabilidade do monolito | reconciliar sem repetir OCR desnecessariamente |

## 6. Procedimento geral de contenção

1. congelar expansão de coortes;
2. registrar horário, versão, coorte e IDs de correlação afetados;
3. distinguir tarefas não iniciadas, em execução, concluídas e ambíguas;
4. desabilitar a rota externa para novos documentos quando necessário;
5. preservar originais, logs redigidos, métricas e checksums;
6. tratar a causa e escolher retry, reprocessamento ou restauração;
7. verificar PostgreSQL, mídia e Tantivy;
8. reabrir tráfego primeiro em pequena coorte após revisão.

Na PoC local, desabilitar a rota significa definir
`OCR_ACL_ENABLED=false` no `.env` e recriar o serviço `webserver` com os mesmos
arquivos Compose. Antes de produção, esse comando deve virar um runbook do
ambiente real e incluir verificação do parser selecionado.

## 7. Runbooks por cenário

### 7.1 OCR Mock ou serviço OCR indisponível

1. confirmar readiness, DNS/rede e logs por `request_id`;
2. interromper novas coortes externas;
3. desabilitar a ACL para novas tarefas se a falha persistir;
4. não repetir tarefas com envio ambíguo sem idempotência;
5. reprocessar pelo legado apenas os IDs confirmados como não concluídos;
6. reativar após probe, chamada sintética e janela de estabilidade.

### 7.2 Timeout de rede

1. classificar conexão versus leitura/total;
2. tratar timeout após envio como resultado desconhecido;
3. procurar resultado por chave idempotente quando essa capacidade existir;
4. na PoC, marcar falha e decidir manualmente pelo reprocessamento;
5. revisar tamanho, páginas, saturação e valores de timeout antes de ajustar.

### 7.3 Contrato incompatível

1. comparar path, header e `schema_version` de produtor e consumidor;
2. bloquear a versão incompatível no readiness/deploy;
3. voltar a ACL/serviço à última combinação compatível ou rotear ao legado;
4. executar testes de contrato antes da reativação;
5. introduzir mudança incompatível somente em nova versão de endpoint.

### 7.4 Resposta inválida

1. rejeitar schema, content type, request id, Base64 ou checksum inválido;
2. não persistir o resultado recebido;
3. registrar metadados seguros e colocar a tarefa em falha visível;
4. desabilitar a versão defeituosa e reprocessar pelo caminho aprovado;
5. adicionar o caso ao teste de contrato/regressão.

### 7.5 Erro de autenticação

1. não registrar o token;
2. verificar montagem do secret, expiração, audiência e relógio;
3. rotacionar/reemitir a credencial pelo mecanismo autorizado;
4. manter o legado para novos documentos enquanto a identidade é corrigida;
5. validar uma chamada sintética antes de retomar.

### 7.6 Resultado OCR divergente

1. em shadow, manter o legado autoritativo e suspender avanço;
2. segmentar divergência por idioma, MIME, páginas e qualidade da imagem;
3. revisar amostras críticas manualmente;
4. em canário, desabilitar novas seleções externas;
5. identificar documentos persistidos, reprocessar pelo legado e reindexar;
6. só retomar após correção, teste e aprovação do novo limiar.

### 7.7 Falha de persistência ou indexação

1. separar sucesso do OCR de falha do monolito;
2. verificar transação, original, archive, thumbnail, registro e sinal;
3. preservar o retorno validado e IDs antes de qualquer nova chamada OCR;
4. usar rotinas oficiais de reprocessamento/reindexação quando aplicáveis;
5. comparar banco, mídia e Tantivy e remover inconsistências apenas com backup;
6. não considerar o documento recuperado até a busca autorizada encontrá-lo.

## 8. Desabilitar versus recuperar

| Ação | Efeito | Não resolve |
|---|---|---|
| desabilitar parser externo | novos consumos deixam de selecionar a ACL | documentos já gravados, índice anterior ou tarefas ambíguas |
| recuperar documentos | corrige uma coorte por restauração/reprocessamento e reindexação | a causa que ainda afeta novos documentos |

A recuperação deve manter um manifesto com original/checksum, document id,
task id, rota usada, backup, ação aplicada e validação final. Desligar a flag é
contenção; não é restauração de dados.

## 9. Critérios de encerramento de incidente

- causa identificada ou risco aceito formalmente;
- novos documentos processados pela rota escolhida;
- tarefas ambíguas reconciliadas;
- coorte afetada recuperada e indexada;
- métricas dentro dos guardrails pela janela acordada;
- testes/runbooks atualizados sem incluir conteúdo sensível.

