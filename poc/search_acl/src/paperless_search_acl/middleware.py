"""Let an authenticated document-list request explicitly use the legacy index."""

from contextvars import ContextVar

force_legacy_search = ContextVar("force_legacy_search", default=False)


class LegacySearchMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        legacy = (
            request.method == "GET"
            and request.path_info == "/api/documents/"
            and request.headers.get("X-Paperless-Search-Mode") == "legacy"
        )
        token = force_legacy_search.set(legacy)
        try:
            return self.get_response(request)
        finally:
            force_legacy_search.reset(token)
