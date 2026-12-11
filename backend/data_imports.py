"""Isolated CSV audit. No uploaded records are written to the original database."""
import csv
import io
import sqlite3
import statistics
from contextlib import closing
from datetime import date
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from database import get_connection
from risk_engine import detect
from ml.anomaly_detector import load_features, feature_matrix, IsolationForest, FEATURES

router = APIRouter()
COLUMNS = ('invoice_id','vendor_id','invoice_number','product_name','order_date','approval_date',
           'ordered_quantity','po_unit_price_paise','receipt_date','received_quantity','invoice_date',
           'billed_quantity','invoice_unit_price_paise','tax_paise','payment_date','payment_paise',
           'second_payment_date','second_payment_paise')
TABLES = ('vendors','purchase_orders','po_items','goods_receipts','invoices','invoice_items','payments')

class ImportRequest(BaseModel):
    csv_text: str


def validate(text):
    if len(text.encode('utf-8')) > 2_000_000:
        raise ValueError('CSV exceeds 2 MB.')
    reader = csv.DictReader(io.StringIO(text.lstrip('\ufeff')), strict=True)
    if reader.fieldnames is None or len(reader.fieldnames) != len(COLUMNS) or set(reader.fieldnames) != set(COLUMNS):
        raise ValueError('CSV headers must match the supplied template exactly.')
    seen = set()
    rows = []
    for line, row in enumerate(reader, 2):
        if len(rows) >= 5000: raise ValueError('Maximum 5,000 invoices per upload.')
        try:
            if None in row or any(v is None for v in row.values()): raise ValueError('Wrong number of columns.')
            r = {k:v.strip() for k,v in row.items()}
            for k in ('invoice_id','vendor_id','invoice_number','product_name'):
                if not r[k] or len(r[k])>160: raise ValueError(f'Invalid {k}.')
            if r['invoice_id'] in seen: raise ValueError('Invoice ID must be unique (invoice number may repeat).')
            seen.add(r['invoice_id'])
            for k in ('order_date','approval_date','receipt_date','invoice_date','payment_date','second_payment_date'):
                if not r[k] and k in ('payment_date','second_payment_date'): continue
                if date.fromisoformat(r[k]).isoformat()!=r[k]: raise ValueError(f'{k} must be YYYY-MM-DD.')
            for k in ('ordered_quantity','po_unit_price_paise','received_quantity','billed_quantity','invoice_unit_price_paise','tax_paise','payment_paise','second_payment_paise'):
                if not r[k] and k in ('payment_paise','second_payment_paise'): r[k]='0'
                r[k]=int(r[k])
                if not 0<=r[k]<=1_000_000_000: raise ValueError(f'{k} outside allowed range.')
            if any(r[k]==0 for k in ('ordered_quantity','po_unit_price_paise','billed_quantity','invoice_unit_price_paise')): raise ValueError('Ordered/billed quantities and unit prices must be positive.')
            if max(r['ordered_quantity'],r['billed_quantity']) * max(r['po_unit_price_paise'],r['invoice_unit_price_paise']) > 10**12: raise ValueError('Line value exceeds demo limit.')
            for d,p in [('payment_date','payment_paise'),('second_payment_date','second_payment_paise')]:
                if bool(r[d]) != bool(r[p]): raise ValueError(f'{d} and positive {p} must be supplied together.')
            rows.append(r)
        except (ValueError, TypeError) as e:
            raise ValueError(f'CSV row {line}: {e}') from e
    if not rows: raise ValueError('CSV contains no invoices.')
    return rows


def analyze(text):
    rows=validate(text)
    with closing(sqlite3.connect(':memory:')) as conn:
        conn.row_factory=sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        with closing(get_connection()) as source:
            for table in TABLES:
                schema=source.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
                if not schema: raise RuntimeError(f'Original schema missing: {table}')
                conn.execute(schema[0])
        for i,r in enumerate(rows,1):
            v, inv=r['vendor_id'],r['invoice_id']; po=f'UPLOAD-PO-{i}'; line=f'UPLOAD-LINE-{i}'
            conn.execute('INSERT OR IGNORE INTO vendors VALUES (?,?,?,?)',(v,v,'Imported',None))
            conn.execute('INSERT INTO purchase_orders VALUES (?,?,?,?,?)',(po,v,r['order_date'],r['approval_date'],None))
            conn.execute('INSERT INTO po_items VALUES (?,?,?,?,?)',(line,po,r['product_name'],r['ordered_quantity'],r['po_unit_price_paise']))
            conn.execute('INSERT INTO goods_receipts VALUES (?,?,?,?)',(f'UPLOAD-GR-{i}',line,r['received_quantity'],r['receipt_date']))
            conn.execute('INSERT INTO invoices VALUES (?,?,?,?)',(inv,v,r['invoice_number'],r['invoice_date']))
            conn.execute('INSERT INTO invoice_items VALUES (?,?,?,?,?,?)',(f'UPLOAD-IL-{i}',inv,line,r['billed_quantity'],r['invoice_unit_price_paise'],r['tax_paise']))
            for j,(d,p) in enumerate([('payment_date','payment_paise'),('second_payment_date','second_payment_paise')],1):
                if r[p]: conn.execute('INSERT INTO payments VALUES (?,?,?,?,?,?)',(f'UPLOAD-PAY-{i}-{j}',inv,r[d],r[p],None,None))
        findings=[dict(f,exception_id=i,status='Open') for i,f in enumerate(detect(conn),1)]
        ml=None
        if len(rows)>=20:
            features=load_features(conn); x=feature_matrix(features,features)
            model=IsolationForest(.05).fit(x); scores=model.score_samples(x); flags=model.flagged(scores)
            cols=list(zip(*x)); med=[statistics.median(c) for c in cols]; sd=[statistics.pstdev(c) or 1 for c in cols]
            ranked=[]
            for pos in sorted(range(len(features)),key=lambda p:(-scores[p],features[p]['invoice_id'])):
                if not flags[pos]: continue
                r=features[pos]; signals=[]
                for j in sorted(range(len(FEATURES)),key=lambda j:-abs(x[pos][j]-med[j])/sd[j])[:3]:
                    if x[pos][j]!=med[j]:
                        name=list(FEATURES)[j]; signals.append(dict(feature=name,label=FEATURES[name],observed=round(x[pos][j],4),reference_median=round(med[j],4)))
                ranked.append(dict(invoice_id=r['invoice_id'],vendor_id=r['vendor_id'],invoice_amount_paise=r['invoice_paise'],paid_amount_paise=r['paid_paise'],anomaly_score=round(scores[pos],6),signals=signals))
            ml=dict(model='Isolation Forest',implementation='pure_python',invoices_analyzed=len(rows),total_flagged=sum(flags),findings=ranked[:50])
        return dict(invoice_count=len(rows),audit=dict(total_findings=len(findings),findings=findings),ml=ml)

@router.post('/api/imports/analyze')
def analyze_csv(payload: ImportRequest):
    try:
        return analyze(payload.csv_text)
    except (ValueError,csv.Error,OverflowError) as exc:
        raise HTTPException(status_code=422,detail=str(exc)) from exc
