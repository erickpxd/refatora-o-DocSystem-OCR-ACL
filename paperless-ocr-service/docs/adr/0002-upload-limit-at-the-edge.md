# ADR 0002: Cap the upload while it streams in, in the application

- Status: accepted
- Context issue: enforce streaming upload limits and the MIME cross-check at the edge

## Context

The 15 MiB limit was checked inside the route, after Starlette had parsed the
whole multipart body into a spooled temporary file (it spills to disk beyond
1 MiB). An oversized or mislabeled upload therefore reached disk, at whatever
size the client chose, before being refused. uvicorn offers no request-body
size option, and the monolith's Compose files put no reverse proxy in front of
the service, so nothing else bounded it. Ghostscript was installed but no code
path used it.

## Decision

**An ASGI middleware in the application** (`ocr_service/limits.py`), placed
between authentication and the route:

- a `Content-Length` above `OCR_SERVICE_MAX_UPLOAD_BYTES + 64 KiB` is answered
  `413 payload_too_large` at once, without reading the body;
- without a `Content-Length` (chunked upload) the bytes are counted as they
  arrive, and the moment the cap is crossed the request is answered `413`, the
  application is told the client disconnected, and the rest is never read. The
  answer is `application/problem+json`, echoes `X-Request-ID` and carries
  `Connection: close`;
- the 64 KiB is room for the multipart framing and the `options` part, so a
  document of exactly the limit still fits; the route keeps the exact check on
  the file part.

Why here and not elsewhere:

- **uvicorn** has no body-size setting to turn on.
- **A reverse proxy** (`client_max_body_size 16m;` in nginx, `request_body` limits
  in Traefik/Envoy) is the right *additional* layer where one exists, and is
  recommended in front of any deployment that exposes the service beyond the
  Compose network, but the Compose stack has none, and relying on it would leave
  the default deployment unprotected.
- **Raising an exception** from the body reader does not work: FastAPI turns any
  error while parsing the body into a generic 400, so the middleware answers on
  its own and discards whatever the application sends afterwards.

Authentication runs first: an anonymous caller gets `401`, never a `413`, so it
learns nothing about limits.

**The MIME cross-check** (file part `Content-Type` against `options.mime_type`,
`400 mime_type_mismatch`) is unchanged and runs before any file byte is read by
the route. It cannot run earlier without parsing multipart by hand; the cap
above is what bounds the cost of a mislabeled upload: at most
`limit + 64 KiB` ever reaches the spool.

**Ghostscript is removed** from the image. No code calls it (page rendering uses
Poppler through `pdf2image`, text and searchable PDFs use Tesseract and `pypdf`).
Removing it dropped the image from 497 MB to 414 MB and one more binary that
parses untrusted PDFs from the attack surface. If a Ghostscript-based step is
ever added, install it then.

## Consequences

- Disk exposure per request is bounded by `limit + 64 KiB`, not by the client.
- The limit is one setting, `OCR_SERVICE_MAX_UPLOAD_BYTES` (default 15 MiB),
  documented in `.env.example` and the OpenAPI document; the OCR Mock and the
  monolith's Compose files use the same default.
- A client that streams past the cap may see the connection close before it has
  finished writing; it gets the `413` when it reads the answer, or a reset if it
  never reads. Both are "rejected".
- The cap applies to bodies of `POST`, `PUT` and `PATCH` on every path; the
  service only has one such route.
