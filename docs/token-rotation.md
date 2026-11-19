# Service token rotation runbook

The Search Service authenticates the monolith with shared secrets from the
environment. The model and its reasons are in
[ADR 0003](adr/0003-service-token-scopes.md): this extends the monolith's
existing service-to-service secret model and adds no OIDC or JWT.

| Variable | Grants | Held by |
| --- | --- | --- |
| `SEARCH_SERVICE_READ_TOKEN` | `search:read` (query) | the monolith's search path |
| `SEARCH_SERVICE_WRITE_TOKEN` | `search:write` (index, bulk, events, reconcile, delete) | backfill and live sync |
| `SEARCH_SERVICE_TOKEN` | both | single-secret deployments |

Each variable accepts a comma-separated list: **every listed secret is accepted**.
That list is the dual-accept window.

Generate a secret with at least 32 random bytes, one that contains no commas or
whitespace:

```bash
openssl rand -hex 32
```

Never paste a secret into a ticket, a chat or a commit, and never run the
service with `set -x`/`docker inspect` output going to a shared log. The service
itself never logs a secret or echoes one in an error.

## Rotate with no downtime (dual-accept window)

Use this for a scheduled rotation or after a suspected leak of one scope. Do
write and read separately; the steps are the same.

1. **Generate** the new secret and store it in the secret store or the `.env`
   used by Compose.
2. **Accept both** on the service: set the variable to `old,new` and restart the
   service.
   ```bash
   SEARCH_SERVICE_WRITE_TOKEN=<old>,<new>
   docker compose up -d search-service
   ```
3. **Verify** that both work (a `200` for each, never a `401`/`403`):
   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' -X POST "$URL/api/v1/search/index/bulk" ...
   ```
4. **Switch the clients** (the monolith) to the new secret and restart or
   redeploy them. Both secrets are still valid, so there is no failing window
   while instances roll over.
5. **Wait** until no client uses the old one. The service logs
   `request denied: unknown token` for a rejected secret, so after step 6 any
   straggler shows up there (without the secret value).
6. **Drop the old secret**: set the variable to `new` only and restart the
   service. From now on the old secret answers `401`.

Roll back at any point before step 6 by pointing the clients to the old secret;
it is still accepted.

## Coordinated restart (short outage accepted)

For a small deployment where a brief failure window is fine: change the secret on
the service and on the monolith in the same maintenance window, restart both, and
run the check below. Requests sent between the two restarts get `401` and should
be retried (an at-least-once sender such as the change events already does).

## Moving from one shared secret to read/write scopes

This is a rotation too, and it also uses the window:

1. Set `SEARCH_SERVICE_READ_TOKEN` and `SEARCH_SERVICE_WRITE_TOKEN` to new
   secrets and **keep** `SEARCH_SERVICE_TOKEN`. Restart the service. The startup
   warning about the shared secret goes away as soon as a scoped one is set.
2. Give the monolith the read secret for query and the write secret for backfill,
   events and reconcile.
3. Unset `SEARCH_SERVICE_TOKEN` and restart the service. The old shared secret
   now answers `401`.

## Check after any change

```bash
# 200: the read secret can query
curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $READ" \
  "$URL/api/v1/search/query?q=test"
# 403: the read secret cannot write (and WWW-Authenticate says why)
curl -si -X POST -H "Authorization: Bearer $READ" -H 'Content-Type: application/json' \
  -d '{}' "$URL/api/v1/search/index" | sed -n '1p;/^www-authenticate/Ip'
# 401: a made-up secret
curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer nope" \
  "$URL/api/v1/search/query?q=test"
```

## What the status codes mean for an operator

| Status | Meaning | Action |
| --- | --- | --- |
| `401` | wrong, missing or already-dropped secret | check what the client sends; `WWW-Authenticate: ... error="invalid_token"` means a secret was sent but is unknown |
| `403` | a valid secret with the wrong scope | give the caller the secret of the right scope |
| `503` | no secret configured for the scope the route needs | set `SEARCH_SERVICE_READ_TOKEN`/`SEARCH_SERVICE_WRITE_TOKEN` or `SEARCH_SERVICE_TOKEN`; the service log names the variable |
