from auth import install_security
from audit_workflow import router as workflow_router
from investigations import router as investigations_router
from advanced_imports import router as datasets_router
from data_imports import router as imports_router
from ml.anomaly_detector import rank_anomalies
from risk_engine import run_audit
from database import get_connection, initialize_database
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from procurement_analytics import (
    procurement_summary,
    case_timeline,
    sample_cases
)

from fastapi import HTTPException, Query

app = FastAPI(
    title="LedgerMatch AI",
    description="Financial Reconciliation and Risk Monitoring Platform",
    version="0.1.0"
)

install_security(app)

@app.get("/")
def root():
    return {
        "application": "LedgerMatch AI",
        "version": "0.1.0",
        "status": "running"
    }


@app.get("/api/health")
def health_check():
    return {
        "status": "healthy",
        "service": "LedgerMatch API"
    }
@app.get("/api/database/status")
def database_status():
    initialize_database()
    conn = get_connection()

    try:
        tables = conn.execute("""
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            AND name NOT LIKE 'sqlite_%'
            ORDER BY name
        """).fetchall()

        return {
            "status": "connected",
            "database": "SQLite",
            "total_tables": len(tables),
            "tables": [table["name"] for table in tables]
        }

    finally:
        conn.close()

@app.post("/api/audit/run")
def execute_audit():
    return run_audit()


@app.get("/api/audit/findings")
def get_audit_findings():
    conn = get_connection()

    try:
        findings = conn.execute("""
            SELECT *
            FROM audit_exceptions
            ORDER BY
                CASE severity
                    WHEN 'High' THEN 1
                    WHEN 'Medium' THEN 2
                    ELSE 3
                END,
                exposure_paise DESC
        """).fetchall()

        return {
            "total_findings": len(findings),
            "findings": [dict(row) for row in findings]
        }

    finally:
        conn.close()
@app.get("/api/procurement/summary")
def get_procurement_summary():
    try:
        return procurement_summary()
    except FileNotFoundError:
        raise HTTPException(
            status_code=503,
            detail="Procurement database not imported"
        )


@app.get("/api/procurement/cases")
def get_procurement_cases(
    limit: int = Query(default=10, ge=1, le=100)
):
    try:
        return sample_cases(limit)
    except FileNotFoundError:
        raise HTTPException(
            status_code=503,
            detail="Procurement database not imported"
        )


@app.get("/api/procurement/cases/{case_id}")
def get_case_timeline(case_id: str):
    try:
        result = case_timeline(case_id)
    except FileNotFoundError:
        raise HTTPException(
            status_code=503,
            detail="Procurement database not imported"
        )

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Procurement case not found"
        )

    return result
@app.get("/api/ml/anomalies")
def get_ml_anomalies(
    limit: int = Query(default=50, ge=1, le=1000),
    contamination: float = Query(default=0.05, gt=0, le=0.5)
):
    return rank_anomalies(
        limit=limit,
        contamination=contamination
    )
app.include_router(imports_router)
app.include_router(datasets_router)
app.include_router(investigations_router)
app.include_router(workflow_router)