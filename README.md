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
.\.venv\Scripts\python.exe -m pip install fastapi uvicorn openpyxl httpx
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

With the backend running, an unauthenticated `curl.exe -i http://localhost:8000/api/audit/findings` should return HTTP 401. In `frontend`, run `npx tsc --noEmit` and `npm run build`, then `npm run start` with the development frontend stopped.

Reported local verification: authentication tests passed, unauthenticated API returned 401, TypeScript and production build succeeded on 11 December 2026. A complete clean-clone installation has not yet been independently verified.

## Security and limitations

- Local prototype, shared workspace rather than tenant-isolated accounts; reviewer names are not a tamper-resistant audit trail.
- Local databases are not encrypted by this application. Use synthetic or authorized records only; do not publish credentials, user/session stores, financial files or review history.
- Public deployment requires HTTPS, secure cookies, appropriate trusted origins/hosts, persistence, access controls and further operational security review. The local server is not a hardened production deployment.
- Import limits: one invoice line per row, up to two payments, a maximum of 5,000 rows and 2 MB per upload; Excel formulas should be converted to values before import.
- Credit notes, returns, authorized advances, multi-currency and organization-specific policies require additional validation.
- Review decisions do not change source transactions. Reports cover rule-based exceptions rather than all ML and BPI analytics.

## Data attribution

BPI Challenge 2019: 4TU.ResearchData, DOI `10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1`. Raw event logs and generated local databases are intentionally excluded from this repository.
