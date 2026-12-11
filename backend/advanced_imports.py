"""CSV/XLSX mapping and opt-in local history. Uses existing isolated audit engine."""
import base64
import binascii
import csv
import io
import re
import sqlite3
import uuid
import zipfile
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from data_imports import COLUMNS, analyze

router = APIRouter(prefix='/api/datasets')
HISTORY = Path(__file__).resolve().parent.parent / 'data' / 'import_history.db'
OPTIONAL = {'payment_date','payment_paise','second_payment_date','second_payment_paise'}
MONEY = {c for c in COLUMNS if c.endswith('_paise')}
ALIASES = {
 'invoice_id': ['invoice id','invoice key','invoice reference id'],
 'vendor_id': ['supplier id','vendor code','supplier code'],
 'invoice_number': ['invoice no','bill number','bill no'],
 'product_name': ['item name','product','description'],
 'order_date': ['po date','purchase order date'],
 'approval_date': ['approved date','po approval date'],
 'ordered_quantity': ['ordered qty','po quantity','po qty'],
 'po_unit_price_paise': ['po unit price','order unit price'],
 'receipt_date': ['grn date','goods receipt date'],
 'received_quantity': ['received qty','grn quantity'],
 'invoice_date': ['bill date'],
 'billed_quantity': ['invoice qty','billed qty','invoice quantity'],
 'invoice_unit_price_paise': ['invoice unit price','billed unit price'],
 'tax_paise': ['tax amount','gst amount'],
 'payment_date': ['first payment date'],
 'payment_paise': ['payment amount','first payment amount'],
 'second_payment_date': ['payment 2 date'],
 'second_payment_paise': ['second payment amount','payment 2 amount'],
}
class Upload(BaseModel):
    name: str
    content_base64: str
    sheet: str | None = None
class MappedUpload(Upload):
    mapping: dict[str,str]
    money_unit: str = 'paise'
    save: bool = False

def normalize(s):
    return re.sub(r'[^a-z0-9]+','',s.lower())

def as_text(v):
    if v is None: return ''
    if isinstance(v,datetime):
        if v.time() != datetime.min.time(): raise ValueError('Dates must not contain a time.')
        return v.date().isoformat()
    if isinstance(v,date): return v.isoformat()
    return str(v).strip()

def read_upload(payload):
    if len(payload.content_base64)>2_666_672: raise ValueError('File exceeds 2 MB.')
    try: raw=base64.b64decode(payload.content_base64,validate=True)
    except (ValueError,binascii.Error) as e: raise ValueError('Invalid file encoding.') from e
    if len(raw)>2_000_000: raise ValueError('File exceeds 2 MB.')
    name=payload.name.lower(); sheets=[]; chosen=None
    if name.endswith('.csv'):
        try: records=csv.reader(io.StringIO(raw.decode('utf-8-sig')),strict=True); records=list(records)
        except (UnicodeError,csv.Error) as e: raise ValueError('Invalid UTF-8 CSV.') from e
    elif name.endswith('.xlsx'):
        try:
            from openpyxl import load_workbook
        except ImportError as e: raise ValueError('Install openpyxl in the backend environment.') from e
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                if sum(i.file_size for i in z.infolist())>40_000_000 or len(z.infolist())>1000: raise ValueError('Expanded Excel file exceeds safety limits.')
            wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=False,keep_links=False)
            try:
                sheets=list(wb.sheetnames); chosen=payload.sheet or sheets[0]
                if chosen not in sheets: raise ValueError('Worksheet not found.')
                ws=wb[chosen]
                if (ws.max_row or 0)>5001 or (ws.max_column or 0)>100: raise ValueError('Maximum 5,000 data rows and 100 columns.')
                records=[]
                for row in ws.iter_rows(max_row=min(ws.max_row or 5002,5002),max_col=min(ws.max_column or 100,100)):
                    if any(c.data_type=='f' for c in row): raise ValueError('Excel formulas are not supported. Paste values first.')
                    records.append([as_text(c.value) for c in row])
            finally: wb.close()
        except (zipfile.BadZipFile,KeyError,IndexError,OSError) as e: raise ValueError('Invalid XLSX workbook.') from e
    else: raise ValueError('Choose a CSV or XLSX file (.xls and .xlsm are unsupported).')
    if not records: raise ValueError('File is empty.')
    headers=[as_text(v) for v in records[0]]
    while headers and not headers[-1]: headers.pop()
    if not headers or len(headers)>100 or any(not h for h in headers) or len(set(headers))!=len(headers): raise ValueError('Headers must be nonempty and unique (maximum 100).')
    rows=[]
    for idx,r in enumerate(records[1:],2):
        r=[as_text(v) for v in r]
        if not any(r): continue
        if len(r)>len(headers) and any(r[len(headers):]): raise ValueError(f'Unexpected cells at row {idx}.')
        rows.append((r+['']*len(headers))[:len(headers)])
        if len(rows)>5000: raise ValueError('Maximum 5,000 data rows.')
    if not rows: raise ValueError('No data rows.')
    return headers,rows,sheets,chosen

def suggestions(headers):
    result={}; used=set()
    for c in COLUMNS:
        names={normalize(c),*(normalize(a) for a in ALIASES.get(c,[]))}
        matches=[h for h in headers if normalize(h) in names and h not in used]
        if len(matches)==1: result[c]=matches[0]; used.add(matches[0])
    return result

def convert(payload):
    headers,rows,_,_=read_upload(payload)
    m=payload.mapping
    if set(m)-set(COLUMNS): raise ValueError('Unknown target field.')
    selected=[v for v in m.values() if v]
    if len(selected)!=len(set(selected)) or any(v not in headers for v in selected): raise ValueError('Map each source column at most once.')
    missing=[c for c in COLUMNS if c not in OPTIONAL and not m.get(c)]
    if missing: raise ValueError('Required mappings: '+', '.join(missing))
    if payload.money_unit not in ('paise','rupees'): raise ValueError('Select paise or rupees.')
    if payload.money_unit=='rupees' and any(normalize(m.get(c,'' )).endswith('paise') for c in MONEY): raise ValueError('A mapped header says paise. Check your money unit.')
    output=io.StringIO(); w=csv.DictWriter(output,fieldnames=COLUMNS); w.writeheader()
    for i,row in enumerate(rows,2):
        d=dict(zip(headers,row)); out={c:d.get(m.get(c,''),'') for c in COLUMNS}
        for c in MONEY:
            if out[c] and payload.money_unit=='rupees':
                try:
                    n=Decimal(out[c])*100
                    if not n.is_finite() or abs(n)>10**9 or n!=n.to_integral_value(): raise ValueError()
                    out[c]=str(int(n))
                except (InvalidOperation,ValueError,OverflowError) as e: raise ValueError(f'Row {i}: {c} must be a valid rupee amount with at most two decimal places.') from e
        w.writerow(out)
    return output.getvalue()

def history_connection():
    HISTORY.parent.mkdir(parents=True,exist_ok=True)
    conn=sqlite3.connect(HISTORY); conn.row_factory=sqlite3.Row
    conn.execute('CREATE TABLE IF NOT EXISTS datasets (id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL, invoice_count INTEGER NOT NULL, csv_text TEXT NOT NULL)')
    return conn

def guard(fn):
    try: return fn()
    except (ValueError,csv.Error,OverflowError) as e: raise HTTPException(422,detail=str(e)) from e

@router.get('/template')
def template():
    from fastapi.responses import Response
    return Response(','.join(COLUMNS)+'\n',media_type='text/csv',headers={'Content-Disposition':'attachment; filename="ledgermatch_template.csv"'})

@router.post('/preview')
def preview(payload: Upload):
    def work():
        h,r,s,c=read_upload(payload)
        return dict(headers=h, sample=r[:5], row_count=len(r), sheets=s, sheet=c, targets=list(COLUMNS), optional=sorted(OPTIONAL), mapping=suggestions(h))
    return guard(work)

@router.post('/analyze')
def mapped_analyze(payload: MappedUpload):
    def work():
        text=convert(payload); result=analyze(text); saved_id=None
        if payload.save:
            saved_id=uuid.uuid4().hex
            with closing(history_connection()) as conn, conn:
                conn.execute('INSERT INTO datasets VALUES (?,?,?,?,?)',(saved_id,payload.name[:200],datetime.now(timezone.utc).isoformat(),result['invoice_count'],text))
        return dict(result,csv_text=text,saved_id=saved_id)
    return guard(work)

@router.get('/history')
def history():
    with closing(history_connection()) as conn:
        return [dict(r) for r in conn.execute('SELECT id,name,created_at,invoice_count FROM datasets ORDER BY created_at DESC')]

@router.get('/history/{dataset_id}')
def load_saved(dataset_id: str):
    with closing(history_connection()) as conn:
        r=conn.execute('SELECT * FROM datasets WHERE id=?',(dataset_id,)).fetchone()
    if r is None: raise HTTPException(404,detail='Saved dataset not found.')
    return guard(lambda:dict(analyze(r['csv_text']),csv_text=r['csv_text'],name=r['name'],saved_id=r['id']))

@router.delete('/history/{dataset_id}')
def delete_saved(dataset_id: str):
    with closing(history_connection()) as conn, conn:
        if not conn.execute('DELETE FROM datasets WHERE id=?',(dataset_id,)).rowcount: raise HTTPException(404,detail='Saved dataset not found.')
    return {'deleted':True}
