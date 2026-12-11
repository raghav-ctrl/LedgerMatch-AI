from contextlib import asynccontextmanager

from auth import install_security
from config import Settings, get_settings
from audit_workflow import router as workflow_router
from investigations import router as investigations_router
from advanced_imports import router as datasets_router
from data_imports import router as imports_router
from ml.anomaly_detector import rank_anomalies
from risk_engine import run_audit
from database import get_connection, initialize_database
from fastapi import APIRouter, FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from procurement_analytics import (
    procurement_summary,
    case_timeline,
    sample_cases
)

from fastapi import HTTPException, Query, Request

router = APIRouter()


def root():
    return {
        "application": "LedgerMatch AI",
        "version": "0.1.0",
        "status": "running"
    }


@router.get("/api/health")
def health_check():
    return {
        "status": "healthy",
        "service": "LedgerMatch API"
    }
@router.get("/api/database/status")
def database_status(request: Request):
    if not request.app.state.settings.demo_mode:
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

@router.post("/api/audit/run")
def execute_audit():
    return run_audit()


@router.get("/api/audit/findings")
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
@router.get("/api/procurement/summary")
def get_procurement_summary():
    try:
        return procurement_summary()
    except FileNotFoundError:
        raise HTTPException(
            status_code=503,
            detail="Procurement database not imported"
        )


@router.get("/api/procurement/cases")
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


@router.get("/api/procurement/cases/{case_id}")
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
@router.get("/api/ml/anomalies")
def get_ml_anomalies(
    limit: int = Query(default=50, ge=1, le=1000),
    contamination: float = Query(default=0.05, gt=0, le=0.5)
):
    return rank_anomalies(
        limit=limit,
        contamination=contamination
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = get_settings() if settings is None else settings
    if settings.static_dir is not None:
        if (not settings.static_dir.is_dir()
                or not (settings.static_dir / 'index.html').is_file()
                or not (settings.static_dir / '_next').is_dir()):
            raise ValueError('LEDGERMATCH_STATIC_DIR must contain a complete Next.js static export.')
        if (settings.data_dir.is_relative_to(settings.static_dir)
                or settings.static_dir.is_relative_to(settings.data_dir)):
            raise ValueError('Static export and financial data directories must be separate.')
    elif settings.cloud_mode:
        raise ValueError('Cloud mode requires LEDGERMATCH_STATIC_DIR with the exported frontend.')

    @asynccontextmanager
    async def lifespan(application):
        if settings.demo_mode:
            from startup import initialize_demo
            await run_in_threadpool(initialize_demo, settings)
        yield

    application = FastAPI(
        title='LedgerMatch AI',
        description='Financial Reconciliation and Risk Monitoring Platform',
        version='0.1.0', lifespan=lifespan,
        docs_url=None if settings.cloud_mode else '/docs',
        redoc_url=None if settings.cloud_mode else '/redoc',
        openapi_url=None if settings.cloud_mode else '/openapi.json',
    )
    install_security(application, settings)
    application.include_router(router)
    application.include_router(imports_router)
    application.include_router(datasets_router)
    application.include_router(investigations_router)
    application.include_router(workflow_router)
    if settings.static_dir is not None:
        # Mount last so no exported asset can bypass an API route or API guard.
        application.mount('/', StaticFiles(directory=settings.static_dir, html=True), name='frontend')
    else:
        application.add_api_route('/', root, methods=['GET'])
    return application


app = create_app()
