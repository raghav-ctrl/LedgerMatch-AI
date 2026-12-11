# LedgerMatch AI

**Financial reconciliation, procurement process intelligence and explainable anomaly screening.**

LedgerMatch AI is a local portfolio prototype designed for finance teams, internal auditors and risk consultants. It combines deterministic purchase-to-pay controls with a custom unsupervised Isolation Forest model and analysis of anonymized corporate procurement event logs. It is an independent review tool, not an accounting system or a fraud determination engine.

## Capabilities

- Five financial controls: duplicate invoice numbers, quantity mismatches, unit-price mismatches, excess/duplicate payments and payments before invoice date.
- CSV and XLSX imports, column mapping, validation, optional saved datasets and investigation evidence.
- Vendor-level risk indicators, review status, assignees, notes, review history and CSV/XLSX/printable HTML reports.
- Procurement activity distributions, workflow transitions and case timelines from BPI Challenge 2019.
- Pure-Python Isolation Forest anomaly ranking with descriptive feature signals.
- Local administrator/auditor authentication, salted PBKDF2-HMAC-SHA256 password hashes and expiring HTTP-only session cookies.
- Next.js interface with light/dark themes and live API data.

## Architecture

```mermaid
flowchart TD
  U[Next.js / TypeScript UI] --> A[FastAPI + local authentication]
  A --> R[SQL reconciliation rules]
  A --> M[Pure-Python Isolation Forest]
  A --> P[Procurement analytics]
  A --> W[Imports and review workflow]
  R --> D[(Synthetic financial SQLite DB)]
  M --> D
  P --> B[(BPI event-log SQLite DB)]
  W --> S[(Local import and review stores)]
  A --> H[(Local authentication store)]
```

## Reported local results

| Metric | Result | Scope |
|---|---:|---|
| Financial invoices | 1,000 | Synthetic dataset |
| Control exceptions | 100 | Synthetic injected cases; 65 high severity |
| Legitimate split-payment cases | 20 | Synthetic dataset |
| ML review candidates | 50 | Full synthetic dataset; 5% target |
| ML holdout precision | 70% | 7 true positives / 10 flagged |
| ML holdout recall | 30.43% | 7 true positives / 23 known failures |
| Procurement cases | 5,000 | First cases in BPI file order |
| Procurement events | 47,938 | Imported BPI subset |
| Distinct purchase documents | 1,747 | Imported BPI subset |
| Distinct vendors | 634 | Imported BPI subset |
| Distinct activities | 38 | Imported BPI subset |

The 70:30 synthetic random holdout is not production validation. The model missed 16 known failure invoices and flagged three legitimate split-payment invoices against the available labels. Scores are not fraud probabilities. Rules and ML review candidates may overlap; exposure across controls must not be treated as confirmed or additive loss.

## Local setup (Windows PowerShell)

Use a supported Node.js LTS release for new deployments. The existing local build used Next.js 16.5.1 and Python 3.14.6. Python dependencies can be installed without NumPy or scikit-learn because the current model uses the standard library.

From the repository root:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe database.py
.\.venv\Scripts\python.exe generate_data.py
.\.venv\Scripts\python.exe risk_engine.py --evaluate
.\.venv\Scripts\python.exe -m ml.anomaly_detector --evaluate
.\.venv\Scripts\python.exe auth.py create-user --username admin --role admin
```

Choose a unique password when prompted. No default account or password is supplied. Generate data only in a fresh database; the generator refuses to overwrite populated records.

### BPI dataset

Obtain BPI Challenge 2019 from the [official challenge page](https://icpmconference.org/2019/icpm-2019/contests-challenges/bpi-challenge-2019/) or [research dataset DOI](https://doi.org/10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1). Check its terms before redistributing. Keep the compressed XES file locally in `data/raw/BPI_Challenge_2019.xes.gz`. From `backend`:

```powershell
.\.venv\Scripts\python.exe import_bpi.py "..\data\raw\BPI_Challenge_2019.xes.gz" --limit 5000
.\.venv\Scripts\python.exe procurement_analytics.py
```

BPI contains historical anonymized event records, not complete accounting data. Financial reconciliation uses a separate synthetic or uploaded dataset. Anonymized BPI amounts are not actual financial losses. The first 5,000 cases are not a representative sample of the entire log.

### Start both servers

Backend terminal (in `backend`):

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --reload
```

Frontend terminal (from repository root):

```powershell
cd frontend
npm ci
npm run dev
```

Visit `http://localhost:3000` and use your locally created account. Use the `localhost` hostname consistently for the cookie-based session. Backend: `http://localhost:8000`.

## Testing

In `backend`, run:

```powershell
.\.venv\Scripts\python.exe test_auth.py
.\.venv\Scripts\python.exe risk_engine.py --evaluate
.\.venv\Scripts\python.exe -m ml.anomaly_detector --evaluate
```

With the backend running, an unauthenticated `curl.exe -i http://localhost:8000/api/audit/findings` should return HTTP 401. In `frontend`, run `npm run typecheck` and `npm run build`, then `npm run start` with the development frontend stopped.

Reported local verification: authentication tests passed, unauthenticated API returned 401, TypeScript and production build succeeded on 11 December 2026. A complete clean-clone installation has not yet been independently verified.

## Render portfolio demo (prepared on `cloud-deployment`)

The Docker build exports Next.js and serves the UI and FastAPI under one HTTPS origin. Node.js 24 builds the frontend; Python 3.14 runs the API as an unprivileged container user. No Node server or paid database is required at runtime. This configuration is a restricted synthetic demonstration; the original two-server local workflow keeps its existing features when cloud/demo environment variables are unset.

Cloud mode requires demo mode, exact trusted hosts, HTTPS origins and an environment-provided auditor account. Login remains required. The frontend displays **Portfolio Demo — Synthetic Data Only**. Uploads, saved datasets, deletion, audit reruns and review changes are disabled on the server as well as in the UI. Authenticated investigations, vendor metrics, ML screening and CSV/XLSX/HTML reports use only the generated synthetic financial dataset. Public API documentation is disabled; `/api/health` and exported UI assets are public.

First startup generates 1,000 synthetic invoices, runs the existing reconciliation engine and creates one restricted auditor account. Subsequent startups verify the synthetic database's provenance and reuse it without duplicating records or changing the account's password hash. Startup refuses unmarked nonempty directories, altered demo data, unexpected accounts and mismatched credentials. Interrupted initialization requires a fresh empty demo directory; it never removes or replaces existing files automatically. The Docker context excludes local data, accounts, sessions, credentials and build artifacts. BPI is not bundled: its views show an unavailable message and its APIs return HTTP 503 when the dataset is absent.

### Environment settings

Use [.env.example](.env.example) as documentation. Backend settings come from the process environment; it does not load `.env` automatically. Supply credentials only through the hosting environment, never in Git, Docker build arguments or frontend public variables.

| Variable | Cloud value / purpose |
| --- | --- |
| `LEDGERMATCH_CLOUD_MODE` | `true`; secure cookies, disabled API docs and required static frontend |
| `LEDGERMATCH_DEMO_MODE` | `true`; enforce synthetic-only read operations |
| `LEDGERMATCH_ALLOWED_HOSTS` | Exact assigned hostname, e.g. `your-service.onrender.com`; comma-separated if using custom domains; no schemes, ports or wildcards |
| `LEDGERMATCH_ALLOWED_ORIGINS` | Exact HTTPS origin, e.g. `https://your-service.onrender.com`; comma-separated; every origin's hostname must be allowed |
| `LEDGERMATCH_DATA_DIR` | `/var/lib/ledgermatch-demo`; fresh isolated storage, outside the original `data/` directory |
| `LEDGERMATCH_STATIC_DIR` | `/app/frontend-out`; complete export, separate from data storage |
| `LEDGERMATCH_DEMO_USERNAME` | Operator-supplied username, 3–64 letters/digits/dots/underscores/hyphens, starting with a letter or digit |
| `LEDGERMATCH_DEMO_PASSWORD` | Operator-supplied unique secret, 12–128 characters; no default |
| `LEDGERMATCH_MAX_REQUEST_BYTES` | `3000000` by default; enforced on actual body bytes, including streamed requests |
| `PORT` | Render provides it; the entry point defaults to `10000` and binds `0.0.0.0` |

`LEDGERMATCH_STATIC_EXPORT=1`, `NEXT_PUBLIC_DEMO_MODE=true` and an empty `NEXT_PUBLIC_API_BASE_URL` are **frontend build settings**, already set in the Dockerfile. Static export disables Cache Components and Partial Prefetching for that build and forces relative API URLs. Runtime environment changes do not change compiled frontend flags. Never put credentials in any `NEXT_PUBLIC_*` value.

### Hosting steps after review and publishing approval

These steps create a live service. Preparing this branch does not publish it or deploy anything.

1. Review and test the `cloud-deployment` changes. Commit and push that branch only after approval.
2. Create a Render account, connect this repository and select the `cloud-deployment` branch. Use a single **Docker Web Service** with the **Free** instance plan. [render.yaml](render.yaml) describes the same service as a Blueprint; it does not include a disk or paid service.
3. Set the exact assigned Render hostname and HTTPS origin in the two allowlists and provide the demo username/password through Render's environment settings. The Blueprint prompts for these four values using `sync: false`. If a hostname is assigned only after service creation, update the variables to the actual hostname before the first successful startup. Do not use wildcard hosts to work around this.
4. Keep automatic deploys off (`autoDeployTrigger: "off"`). Confirm the branch, free plan and environment values before initiating the first approved deployment. Creating a service/Blueprint can itself start a deployment; do not do it before approval.
5. Check `/api/health`, load the HTTPS homepage and sign in using the restricted auditor credentials. Confirm findings and reports work, BPI is unavailable, and imports/review writes remain blocked. Share auditor access privately with intended reviewers; credentials are never displayed on the website.

Render HTTP health checks use the service's external hostname, or a verified custom domain. Include each domain you configure in both allowlists. See [Render health checks](https://render.com/docs/health-checks) and the [Blueprint reference](https://render.com/docs/blueprint-spec).

### Deployment verification

From `backend`, with cloud/demo variables unset in the test shell:

```powershell
.\.venv\Scripts\python.exe test_auth.py
.\.venv\Scripts\python.exe -m unittest -v test_cloud
```

The cloud tests create disposable synthetic databases and never open the original financial data. They cover configuration validation, Secure/HttpOnly/SameSite cookies, allowed hosts/origins, authentication boundaries, disabled docs, demo write protection, rejection of user-supplied CSV/dataset selectors, read-only investigations and all report formats, missing BPI, idempotent initialization, preservation of existing unmarked data and declared/streamed request-size limits.

From `frontend`:

```powershell
$env:LEDGERMATCH_STATIC_EXPORT = '1'
$env:NEXT_PUBLIC_DEMO_MODE = 'true'
$env:NEXT_PUBLIC_API_BASE_URL = ''
npm run typecheck
npm run build
Remove-Item Env:LEDGERMATCH_STATIC_EXPORT, Env:NEXT_PUBLIC_DEMO_MODE, Env:NEXT_PUBLIC_API_BASE_URL
```

The static output is `frontend/out`. To return to the usual local Next.js workflow, clear these build variables and run `npm run dev` (or rebuild before `npm run start`).

If Docker is installed, run from the repository root:

```powershell
docker build -t ledgermatch-ai:demo .
docker run --rm --env-file .env -p 10000:10000 ledgermatch-ai:demo
```

The optional `.env` for `docker run` must contain operator-supplied cloud values and credentials; Git and Docker exclude it. Do not mount the original local `data/` directory. Full login testing requires HTTPS and an allowed hostname: cloud cookies intentionally do not authenticate requests over plain HTTP. For the original HTTP development workflow, use the local setup above.

Verified on 11 December 2026: existing authentication regression passed; all 19 cloud tests passed; frontend typecheck and static export passed. A smoke test served the actual export and all 13 homepage-linked assets through FastAPI, authenticated with a Secure cookie, returned 100 control findings and 50 ML candidates, denied unauthenticated financial access and returned 503 for missing BPI. Isolated synthetic evaluation retained 100 true-positive rule findings with zero false positives/negatives and no legitimate split-payment flags; ML holdout remained 7 true positives, 3 false positives and 16 false negatives.

Docker is not installed/on PATH in the current environment, so the container build/run has **not** been tested. No live Render deployment, Linux container verification, resource-limit benchmark or browser interaction/visual verification has been performed. Starlette emits a non-failing deprecation warning for the existing httpx TestClient dependency.

### Hosting limitations

Render's free web services sleep after 15 minutes without inbound traffic; wake-up takes time. Their files, including demo databases and sessions, are lost on restart, redeployment or spin-down and are generated again on startup. Monthly free allowances also apply. See [Render's free-service documentation](https://render.com/docs/free). Keep this service limited to a portfolio demonstration. No real financial data, permanent review history or durable credentials store is provided. Login throttling is process-local and resets on restart; the entry point uses one worker. Credentials must be supplied again through the environment after a new ephemeral instance starts.

## Security and limitations

- Local prototype, shared workspace rather than tenant-isolated accounts; reviewer names are not a tamper-resistant audit trail.
- Local databases are not encrypted by this application. Use synthetic or authorized records only; do not publish credentials, user/session stores, financial files or review history.
- Public deployment requires HTTPS, secure cookies, appropriate trusted origins/hosts, persistence, access controls and further operational security review. The local server is not a hardened production deployment.
- Import limits: one invoice line per row, up to two payments, a maximum of 5,000 rows and 2 MB per upload; Excel formulas should be converted to values before import.
- Credit notes, returns, authorized advances, multi-currency and organization-specific policies require additional validation.
- Review decisions do not change source transactions. Reports cover rule-based exceptions rather than all ML and BPI analytics.

## Data attribution

BPI Challenge 2019: 4TU.ResearchData, DOI `10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1`. Raw event logs and generated local databases are intentionally excluded from this repository.
