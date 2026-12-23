"""ACL de busca do Paperless-ngx (monólito → Search Service).

Pacote carregado pela ``AppConfig`` ``paperless_search_acl.apps.SearchAclAppConfig``
(via ``PAPERLESS_APPS``). O ``ready()`` instala o roteador sobre os métodos de
leitura de ``TantivyBackend`` (``search_ids``/``highlight_hits``); escritas do
índice, autocompletar e "mais como este" permanecem no legado.

Fluxo (flag ``SEARCH_ACL_ENABLED``):

* **false** — os métodos legados são chamados sem nenhuma requisição HTTP
  (comportamento idêntico ao monólito puro);
* **true** — consultas simples roteadas para ``GET /api/v1/search/query`` do
  Search Service, com retries, fallback para o índice legado e eventos
  estruturados; permissões continuam sendo aplicadas pelo monólito.
"""

__version__ = "0.1.0"
