"""Dataset-scoped review decisions and exports for the local LedgerMatch prototype."""
import csv
import hashlib
import html
import io
import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field
from investigations import active_database
from risk_engine import detect

router = APIRouter(prefix='/api/workflow', tags=['Audit workflow'])
DB = Path(__file__).resolve().parent.parent / 'data' / 'review_history.db'
STATUSES = ('Open', 'Under investigation', 'Resolved', 'Dismissed')

class Source(BaseModel):
    csv_text: str | None = None
    name: str = Field(default='Original synthetic demo', max_length=240)

class Decision(Source):
    finding_key: str = Field(max_length=64)
    status: Literal['Open', 'Under investigation', 'Resolved', 'Dismissed']
    assignee: str = Field(default='', max_length=120)
    note: str = Field(default='', max_length=1500)

class Export(Source):
    format: Literal['csv', 'xlsx', 'html']


def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    c.execute('''CREATE TABLE IF NOT EXISTS review_events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        dataset_key TEXT NOT NULL, finding_key TEXT NOT NULL,
        status TEXT NOT NULL, assignee TEXT NOT NULL, note TEXT NOT NULL,
        updated_at TEXT NOT NULL)''')
    c.execute('CREATE INDEX IF NOT EXISTS review_lookup ON review_events(dataset_key,finding_key,event_id)')
    c.commit()
    return c


def snapshot(source):
    if source.csv_text is not None and len(source.csv_text.encode('utf-8')) > 2_000_000:
        raise HTTPException(422, 'CSV exceeds 2 MB.')
    scope = 'demo' if source.csv_text is None else 'upload:'+hashlib.sha256(source.csv_text.encode('utf-8')).hexdigest()
    try:
        with active_database(source.csv_text) as c:
            count = c.execute('SELECT COUNT(*) FROM invoices').fetchone()[0]
            findings = detect(c)
    except (ValueError, csv.Error, OverflowError) as e:
        raise HTTPException(422, str(e)) from e
    for f in findings:
        f['finding_key'] = hashlib.sha256(json.dumps(f,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return scope, count, findings


def read_state(c, scope, findings):
    history = {}
    keys = {f['finding_key'] for f in findings}
    for e in c.execute('SELECT finding_key,status,assignee,note,updated_at FROM review_events WHERE dataset_key=? ORDER BY event_id DESC',(scope,)):
        row = dict(e); key = row.pop('finding_key')
        if key in keys: history.setdefault(key, []).append(row)
    return [dict(f, **(history.get(f['finding_key'],[{'status':'Open','assignee':'','note':'','updated_at':None}])[0]), history=history.get(f['finding_key'],[])) for f in findings]


def summary(source, scope, count, findings, conn):
    result = read_state(conn, scope, findings)
    return {'dataset_key':scope, 'dataset_name':source.name if source.csv_text is not None else 'Original synthetic demo', 'invoice_count':count, 'total_findings':len(result), 'by_status':{s:sum(f['status']==s for f in result) for s in STATUSES}, 'by_severity':dict(Counter(f['severity'] for f in result)), 'findings':result}

@router.post('/list')
def list_reviews(source: Source):
    scope, count, findings = snapshot(source)
    with closing(connect()) as c: return summary(source,scope,count,findings,c)

@router.post('/update')
def update(decision: Decision):
    scope, count, findings = snapshot(decision)
    if not any(f['finding_key']==decision.finding_key for f in findings):
        raise HTTPException(404,'Finding not present in current dataset. Refresh and try again.')
    note=decision.note.strip(); assignee=decision.assignee.strip()
    if decision.status in ('Resolved','Dismissed') and not note:
        raise HTTPException(422,'A resolution or dismissal reason is required.')
    with closing(connect()) as c:
        with c:
            c.execute('INSERT INTO review_events(dataset_key,finding_key,status,assignee,note,updated_at) VALUES (?,?,?,?,?,?)',(scope,decision.finding_key,decision.status,assignee,note,datetime.now(timezone.utc).isoformat()))
        return summary(decision,scope,count,findings,c)

HEADERS = ['Record ID','Control','Severity','Exposure (INR)','Review status','Assigned to','Review note','Last updated (UTC)','Evidence']
DISCLAIMER = 'Current rule-based findings only. Exposure can overlap and is not confirmed loss. Review status is a human decision, not evidence that a control violation disappeared. ML and BPI analytics are excluded.'

def report_rows(result):
    return [[f['record_id'],f['control_name'],f['severity'],f['exposure_paise']/100,f['status'],f['assignee'],f['note'],f['updated_at'] or '',f['description']] for f in result['findings']]

def csv_safe(v):
    return "'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@','\t','\r','\n')) else v

@router.post('/export')
def export(payload: Export):
    result=list_reviews(payload); rows=report_rows(result)
    stamp=datetime.now(timezone.utc).isoformat()
    meta=[['Dataset',result['dataset_name']],['Generated UTC',stamp],['Invoices',result['invoice_count']],['Control findings',result['total_findings']],*[[s,n] for s,n in result['by_status'].items()],['Scope',DISCLAIMER]]
    if payload.format=='csv':
        out=io.StringIO(); writer=csv.writer(out); writer.writerow(['Dataset','Generated UTC']+HEADERS)
        for row in rows: writer.writerow([csv_safe(v) for v in [result['dataset_name'],stamp]+row])
        return Response(out.getvalue().encode('utf-8-sig'),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="ledgermatch_audit.csv"'})
    if payload.format=='xlsx':
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill, Alignment
            from openpyxl.utils import get_column_letter
        except ImportError as e: raise HTTPException(503,'Excel export requires a working openpyxl installation.') from e
        wb=Workbook(); ws=wb.active; ws.title='Summary'; detail=wb.create_sheet('Exceptions')
        def add(sheet, row):
            sheet.append(row)
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value,str): cell.data_type='s'
        add(ws,['LedgerMatch audit report','Value'])
        for row in meta: add(ws,row)
        add(detail,HEADERS)
        for row in rows: add(detail,row)
        for sheet,widths in [(ws,[26,100]),(detail,[22,30,15,20,24,24,50,34,70])]:
            sheet.freeze_panes='A2'
            for cell in sheet[1]: cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='17665A')
            for i,w in enumerate(widths,1): sheet.column_dimensions[get_column_letter(i)].width=w
        for cell in detail['D'][1:]: cell.number_format='#,##0.00'
        detail.auto_filter.ref=detail.dimensions
        ws['B10'].alignment=Alignment(wrap_text=True)
        ws.row_dimensions[10].height=70
        out=io.BytesIO();wb.save(out)
        return Response(out.getvalue(),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':'attachment; filename="ledgermatch_audit.xlsx"'})
    def cell(v): return html.escape(f'{v:,.2f}' if isinstance(v,float) else str(v))
    body=''.join('<tr>'+''.join('<td>'+cell(v)+'</td>' for v in row)+'</tr>' for row in rows)
    headings=''.join('<th>'+cell(v)+'</th>' for v in HEADERS)
    info=''.join('<dt>'+cell(k)+'</dt><dd>'+cell(v)+'</dd>' for k,v in meta)
    doc='<!doctype html><html lang="en"><meta charset="utf-8"><title>LedgerMatch audit report</title><style>body{font:13px Arial;color:#183039;margin:28px}h1{color:#17665a}dl{display:grid;grid-template-columns:160px 1fr;gap:6px}dd{margin:0}table{width:100%;border-collapse:collapse;font-size:10px;overflow-wrap:anywhere}td,th{border:1px solid #ccd9d9;padding:6px;text-align:left;vertical-align:top}th{background:#e5f0ee}thead{display:table-header-group}tr{break-inside:avoid}@page{size:A4 landscape;margin:12mm}@media print{body{margin:0}}</style><h1>LedgerMatch AI | Audit report</h1><p>Local prototype · independent review required</p><dl>'+info+'</dl><h2>Current exceptions register</h2><table><thead><tr>'+headings+'</tr></thead><tbody>'+body+'</tbody></table></html>'
    return Response(doc,media_type='text/html',headers={'Content-Disposition':'attachment; filename="ledgermatch_audit.html"'})
