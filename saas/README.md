# saas: Notes, a multi-tenant app on our PaaS

Teams sign up, add members and keep notes. Each team (a SaaS customer) sees only its own data.

| Where | What |
|---|---|
| `app/app.py` | Flask app: sign-up, login, notes, members, JSON API (`X-API-Key`), `/healthz`, `/api/usage` |
| `app/db.py` | PostgreSQL schema; customers kept apart by a customer filter in every query **and** row-level security (FORCEd, so even a forgotten `WHERE` can't leak) |
| `tests/` | lint + unit tests + isolation tests against a real PostgreSQL |
| `Dockerfile` | the image `saas:<commit sha>` |
| `deploy.sh` | puts it on the PaaS with the PaaS CLI only |
| `smoke.sh` | health URL (with the expected version) and one real page |
| `../.github/workflows/saas.yml` | the application pipeline |

## Keeping customers apart

1. The customer comes from the login cookie (signed with `SECRET_KEY`) or the API key, never from
   the request: there is no URL or field that names a customer.
2. Every query has `customer_id = <mine>`.
3. Row-level security: each transaction sets `app.customer_id`; the policies on `users`, `notes`
   and `api_keys` only show and accept rows of that customer. The app refuses to start with a
   database role that would bypass this (superuser or `BYPASSRLS`). The PaaS gives it an ordinary
   database owner (`--db saas`).
4. Another customer's note by number answers 404, not 403, so nobody learns which ids exist.

`tests/test_app.py` proves 1–4 with two customers.

## Usage per customer

Every logged-in or API request counts for its customer (in memory, added to the `usage` table
every 10 s). `GET /api/usage` with `Authorization: Bearer $USAGE_TOKEN` lists the totals; the
provider's meter turns them into the `saas-requests` charge (`provider/meter/paas_usage.py saas`).

## Running the tests

```sh
pip install -r requirements-dev.txt
docker run -d --name notes-test -e POSTGRES_PASSWORD=test -p 55432:5432 postgres:16-alpine
TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/postgres pytest -q
ruff check app tests
```

`TEST_DATABASE_URL` is a superuser; the tests make an ordinary role for the app themselves.

## Deploying by hand (the pipeline does this on every push to main)

```sh
export PAAS_URL=... PAAS_TOKEN=... SAAS_SECRET_KEY=... SAAS_USAGE_TOKEN=...
sh saas/deploy.sh saas-staging ghcr.io/<org>/saas:<sha> && sh saas/smoke.sh saas-staging <sha>
sh saas/deploy.sh saas         ghcr.io/<org>/saas:<sha> && sh saas/smoke.sh saas <sha>
```
