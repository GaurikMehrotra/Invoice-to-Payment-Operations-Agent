# Hosted demo deployment (free tiers)

| Part | Service | Free-tier notes |
|---|---|---|
| Frontend (Next.js) | Vercel | static + server rendering; `NEXT_PUBLIC_API_URL` is baked in at build time |
| API + queue worker | Render web service (Docker) | sleeps after ~15 min without traffic; the worker runs inside the API process |
| PostgreSQL 16 | Neon | scales to zero when idle; row-level security works as locally |
| Invoice files | Supabase Storage (S3-compatible API) | private bucket; the app talks to it with S3 access keys |
| AI | Gemini API (Google AI Studio), optional | start without a key: demo mode, labelled DEMO everywhere |
| Rate limits | Upstash Redis, optional | without it rate limits use PostgreSQL |

What runs where is set by environment variables only. Nothing in the code is specific to these vendors except the
two adapters: S3 storage (`backend/ap_agent/adapters/s3_store.py`) and the Gemini provider.

**Safety properties are unchanged on the hosted demo.** Payments are simulated. Approvals need a human with the right
role and limits. Tenant isolation is enforced by PostgreSQL row-level security. The one difference from production is
malware scanning: no scanner fits on a free instance, so `AP_ENVIRONMENT=demo` allows the same visibly flagged
"scan unavailable" bypass as development. Every affected document says so, and nothing is reported as scanned.
`AP_ENVIRONMENT=demo` still requires a real JWT secret and encryption key, exactly like production.

## 1. Neon (database)
1. Create a project (PostgreSQL 16 or 17). In **Databases**, create a database named `ap_agent`, owned by the
   default owner role (for example `neondb_owner`).
2. Open the **SQL editor** on that database and run [`deploy/neon/roles.sql`](../../deploy/neon/roles.sql) after
   replacing the password. It creates `ap_app`, the runtime role that row-level security applies to. Create it with
   SQL as shown, not in the console (console roles get elevated privileges). The final `SELECT` must show `f` for
   both `rolsuper` and `rolbypassrls`.
3. Under **Connect**, turn **connection pooling off** and copy two connection strings for `ap_agent`: the owner role
   (migrations, local only) and `ap_app` (the app). Use the direct host, without `-pooler`. The app's driver
   (asyncpg) uses prepared statements, which a transaction-mode pooler breaks. The `?sslmode=require` suffix is fine
   as it is; the app converts it.

## 2. Supabase (invoice files)
1. Create a project. In **Storage**, create a bucket named `invoices` and keep it **private**.
2. In **Project Settings → Storage → S3 Connection**, note the endpoint
   (`https://<project-ref>.supabase.co/storage/v1/s3`) and region, then create an **S3 access key**. The secret is
   shown once.
3. Only the API uses these keys. The browser never gets a storage URL: documents are streamed by the API after an
   authorization check and an integrity re-hash.

## 3. Fill in the settings file
Copy [`deploy/render.env.example`](../../deploy/render.env.example) to `deploy/.env.render`. That name is
git-ignored; never commit the filled-in copy. Fill in the Neon URLs, the Supabase values and two generated secrets
(the commands are in the file). Keep `AP_ENCRYPTION_KEYS` somewhere safe: the seed encrypts demo connector secrets
with it, and Render must use the same value. `AP_CORS_ORIGINS` can stay a placeholder until step 6.

## 4. Render (API + worker)
1. **New → Blueprint**, pick this repository. [`render.yaml`](../../render.yaml) defines one free web service built
   from [`backend/Dockerfile`](../../backend/Dockerfile): Ubuntu 24.04, Python 3.12, Tesseract OCR, dependencies
   exactly as in `uv.lock`.
2. Render asks for the values marked `sync: false`. Paste them from `deploy/.env.render`, all except
   `AP_MIGRATION_DATABASE_URL`: the owner role stays on your machine. Leave `AP_AI_MODEL` and `AP_GEMINI_API_KEY`
   empty for now.
3. After the deploy, open `https://<service>.onrender.com/readyz`. It should show `"database": "ok"`. It reports
   `not_ready` if the database is unreachable or the runtime role could bypass row-level security. The schema
   doesn't exist yet; the next step creates it.

## 5. Create the schema and seed the demo organization (from your machine, once)
With Docker Desktop (recommended; the image includes Tesseract, which the scanned demo invoice needs). On Windows,
run these in PowerShell from the repository root:

```bash
docker build -t ap-agent-api backend
```

```bash
docker run --rm --env-file deploy/.env.render ap-agent-api sh -c "alembic upgrade head && python -m ap_agent.demo.seed --invoices all"
```

Without Docker, use `uv` from `backend/`. Load the file into the current PowerShell session, then run the
migrations and the three-invoice seed (the text PDFs; the full set's scanned invoice needs a local Tesseract):

```bash
Get-Content ..\deploy\.env.render | Where-Object { $_ -match '^[A-Z_]+=' } | ForEach-Object { $k, $v = $_ -split '=', 2; Set-Item "env:$k" $v }
```

```bash
uv run alembic upgrade head
```

```bash
uv run python -m ap_agent.demo.seed --invoices three
```

The seed prints the demo users and their shared demo password. These are the sign-ins for the hosted demo, so put
them in your README or portfolio if you want visitors to try it. It also prints a demo MCP token and webhook secret.
They work only for the demo organization; keep them private.

Later schema changes: run the same `alembic upgrade head` before or right after deploying the new code.
To reset the demo, drop and recreate the Neon database (or branch it, see below), run `roles.sql`'s `GRANT` again,
then repeat this step.

## 6. Vercel (frontend)
1. **Add New → Project**, import this repository, set **Root Directory** to `frontend` (framework: Next.js).
2. Add the environment variable `NEXT_PUBLIC_API_URL` = `https://<service>.onrender.com` (no trailing slash) and
   deploy.
3. Back in Render, set `AP_CORS_ORIGINS` to `["https://<your-app>.vercel.app"]` and save; Render restarts the
   service. The browser calls the API directly with bearer tokens, so this exact origin must be listed. Vercel preview
   deployments have other URLs and are not allowed unless you add them.
4. Changing `NEXT_PUBLIC_API_URL` later needs a Vercel redeploy, because the value is fixed at build time.

## 7. Adding the Gemini key later
Create a key in Google AI Studio. In Render, set `AP_AI_PROVIDER=gemini`, `AP_AI_MODEL` (a model id AI Studio lists
for your key) and `AP_GEMINI_API_KEY`, then save. The AI badge in the top bar and `GET /api/ai/status` switch from
DEMO to live. Free-tier prompts may be used by Google to improve its products, so keep this deployment on synthetic
demo data. See [AI_PROVIDER_CONFIGURATION.md](AI_PROVIDER_CONFIGURATION.md). If the key or model id is missing, the
app stays on the labelled demo provider and `/api/ai/status` notes the misconfiguration. If the key is rejected,
calls are recorded as failed (`authentication`) in Dashboards → AI and the invoices stay with human reviewers.
Demo output is never presented as a model's.

## 8. Optional: Upstash Redis
Create a Redis database and set `AP_REDIS_URL` to its `rediss://` URL in Render. It is used for MCP and API rate
limits only; the task queue is in PostgreSQL either way.

## How the free tiers behave
- **Cold starts.** After about 15 minutes without requests Render stops the service, and Neon suspends the compute
  shortly after. The next visitor waits up to about a minute while both wake. Queued jobs (extraction, matching) are
  rows in PostgreSQL, so they simply resume. `/healthz` answers without the database; use it for uptime checks.
- **The in-process worker** (`AP_RUN_WORKER_IN_API=true`) polls quickly for a minute after every write request, then
  backs off to `AP_WORKER_IDLE_POLL_SECONDS` (120 s), with housekeeping every `AP_WORKER_SWEEP_SECONDS` (600 s). That
  keeps idle database traffic low. For a paid setup, run `python -m ap_agent.worker` as a separate background worker
  and leave `AP_RUN_WORKER_IN_API` unset.
- **Memory.** The free instance has 512 MB. OCR of a large multi-page scan is the heaviest operation; uploads are
  capped by `AP_MAX_UPLOAD_BYTES` (15 MB).
- **Neon branches** are a cheap way to reset: keep a seeded branch and restore from it.

## Moving to production
Use `AP_ENVIRONMENT=production`. Production refuses to start with `AP_SCAN_UNAVAILABLE_POLICY=allow_dev`, so run
ClamAV (`AP_SCANNER=clamav`) and set the policy to `block`. Run the worker as its own process. Use a paid AI tier
whose terms fit the data, and real (not demo) users.
