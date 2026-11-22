"""AppConfig que ativa o roteamento de busca no carregamento do Django.

Registrada via ``PAPERLESS_APPS=paperless_search_acl.apps.SearchAclAppConfig``
(mecanismo nativo do Paperless para apps extras). O ``ready()`` roda durante
``django.setup()`` — antes da URLconf, dos views e dos workers Celery — então
todo processo que usa o Paperless (webserver, Celery) recebe o roteador.

Com a flag ``SEARCH_ACL_ENABLED=false`` o roteador instalado repassa tudo ao
legado sem HTTP; com ``true``, as consultas simples vão ao Search Service com
fallback. Nenhuma escrita de índice é alterada.
"""

from __future__ import annotations

from django.apps import AppConfig
from django.conf import settings


class SearchAclAppConfig(AppConfig):
    name = "paperless_search_acl"
    verbose_name = "Search ACL (roteamento para o Search Service)"

    def ready(self) -> None:
        from documents.search import TantivyBackend

        from paperless_search_acl.patching import install_search_routing

        install_search_routing(TantivyBackend)
        middleware = "paperless_search_acl.middleware.LegacySearchMiddleware"
        if middleware not in settings.MIDDLEWARE:
            settings.MIDDLEWARE = [middleware, *settings.MIDDLEWARE]
