"""Read-only BPI Challenge procurement analytics for LedgerMatch AI.
Run: python procurement_analytics.py [--case CASE_ID]
Uses the bpi2019.db produced by import_bpi.py. No external dependencies.
"""
import argparse
from contextlib import contextmanager
from pathlib import Path
import json
import sqlite3
from data_paths import DATA_DIR

DB_PATH = DATA_DIR / 'bpi2019.db'

@contextmanager
def connect(db_path=None):
    path = Path(db_path if db_path is not None else DB_PATH).resolve()
    if not path.is_file():
        raise FileNotFoundError(f'BPI database missing: {path}. Run import_bpi.py first.')
    conn = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()

def rows(conn, sql, params=()):
    return [dict(row) for row in conn.execute(sql, params)]

def procurement_summary(db_path=None):
    with connect(db_path) as conn:
        metadata = dict(conn.execute('SELECT key,value FROM bpi_import_metadata').fetchall())
        counts = dict(conn.execute('''SELECT
            (SELECT COUNT(*) FROM bpi_cases) AS total_cases,
            (SELECT COUNT(DISTINCT NULLIF(TRIM(purchase_document), '')) FROM bpi_cases) AS distinct_purchase_documents,
            (SELECT COUNT(DISTINCT NULLIF(TRIM(vendor), '')) FROM bpi_cases) AS distinct_vendors,
            (SELECT COUNT(*) FROM bpi_events) AS total_events,
            (SELECT COUNT(DISTINCT activity) FROM bpi_events) AS distinct_activities,
            (SELECT COUNT(*) FROM bpi_events WHERE julianday(timestamp) IS NULL) AS events_without_valid_timestamp
        ''').fetchone())
        activities = rows(conn, '''SELECT activity, COUNT(*) AS event_count,
            COUNT(DISTINCT case_id) AS case_count FROM bpi_events
            GROUP BY activity ORDER BY event_count DESC, activity''')
        categories = rows(conn, '''SELECT COALESCE(NULLIF(TRIM(item_category), ''), 'Unknown') AS category,
            COUNT(*) AS case_count FROM bpi_cases GROUP BY 1 ORDER BY 2 DESC,1''')
        transitions = rows(conn, '''WITH ordered AS (
            SELECT activity AS from_activity, LEAD(activity) OVER
              (PARTITION BY case_id ORDER BY event_order) AS to_activity FROM bpi_events)
            SELECT from_activity,to_activity,COUNT(*) AS transition_count FROM ordered
            WHERE to_activity IS NOT NULL GROUP BY 1,2 ORDER BY 3 DESC,1,2 LIMIT 20''')
        cancellations = rows(conn, '''SELECT activity, COUNT(*) AS event_count,
            COUNT(DISTINCT case_id) AS case_count FROM bpi_events
            WHERE LOWER(activity) LIKE 'cancel %' OR LOWER(activity) LIKE 'reverse %'
            GROUP BY 1 ORDER BY 2 DESC,1''')
        cancellation_cases = conn.execute('''SELECT COUNT(DISTINCT case_id) FROM bpi_events
            WHERE LOWER(activity) LIKE 'cancel %' OR LOWER(activity) LIKE 'reverse %' ''').fetchone()[0]
        # Case-level proxy, not matched invoice-level payment duration. Use the first
        # recorded receipt and first subsequent clearing by event order, with valid timestamps.
        duration = dict(conn.execute('''WITH first_receipt AS (
            SELECT case_id, MIN(event_order) AS receipt_order FROM bpi_events
            WHERE activity = 'Record Invoice Receipt' GROUP BY case_id
        ), first_clear AS (
            SELECT r.case_id,r.receipt_order, MIN(e.event_order) AS clear_order
            FROM first_receipt r JOIN bpi_events e ON e.case_id=r.case_id
            AND e.event_order>r.receipt_order AND e.activity='Clear Invoice'
            GROUP BY r.case_id,r.receipt_order
        ), elapsed AS (
            SELECT julianday(c.timestamp)-julianday(r.timestamp) AS days
            FROM first_clear p JOIN bpi_events r ON r.case_id=p.case_id AND r.event_order=p.receipt_order
            JOIN bpi_events c ON c.case_id=p.case_id AND c.event_order=p.clear_order
        ) SELECT (SELECT COUNT(*) FROM first_receipt) AS cases_with_invoice_receipt,
            COUNT(*) AS cases_with_subsequent_clear_event,
            COUNT(CASE WHEN days>=0 THEN 1 END) AS valid_duration_cases,
            COUNT(CASE WHEN days IS NULL OR days<0 THEN 1 END) AS invalid_duration_cases,
            ROUND(AVG(CASE WHEN days>=0 THEN days END),2) AS average_days,
            ROUND(MAX(CASE WHEN days>=0 THEN days END),2) AS max_days
            FROM elapsed''').fetchone())
        return {'source': metadata, 'counts': counts, 'activities': activities,
                'purchase_categories': categories, 'top_transitions': transitions,
                'cancellation_or_reversal_activities': cancellations,
                'cases_with_cancellation_or_reversal': cancellation_cases,
                'invoice_clearing_duration': duration,
                'limitations': [
                    'Cases represent purchase order line items, not unique invoices or purchase orders.',
                    'Clearing duration is a case-level proxy from first invoice receipt to first subsequent clearing event; it does not match individual invoices or prove cash payment.',
                    'Cancellation/reversal events are investigation signals, not confirmed errors or fraud.',
                    'Transitions follow original event order; imported subsets are not representative samples.',
                    'No synthetic data or financial exposure amounts are included.'
                ]}

def case_timeline(case_id, db_path=None):
    with connect(db_path) as conn:
        case = conn.execute('SELECT * FROM bpi_cases WHERE case_id=?',(case_id,)).fetchone()
        if case is None:
            return None
        events = rows(conn, '''SELECT event_order,activity,timestamp,actor,net_worth_eur_anonymized
            FROM bpi_events WHERE case_id=? ORDER BY event_order''',(case_id,))
        return {'case':dict(case),'events':events}

def sample_cases(limit=10, db_path=None):
    if not 1 <= limit <= 100:
        raise ValueError('limit must be between 1 and 100')
    with connect(db_path) as conn:
        return rows(conn, '''SELECT case_id,purchase_document,item_category,vendor
            FROM bpi_cases ORDER BY case_id LIMIT ?''',(limit,))

if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',type=Path,default=DB_PATH)
    p.add_argument('--case')
    args=p.parse_args()
    if args.case:
        result=case_timeline(args.case,args.db)
        if result is None:
            p.error('Case not found.')
    else:
        result=procurement_summary(args.db)
        result['sample_cases']=sample_cases(5,args.db)
    print(json.dumps(result,indent=2,ensure_ascii=False))
