"""Read-only transaction evidence and vendor metrics for active financial data."""
import csv
import sqlite3
from contextlib import closing, contextmanager
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from database import get_connection
from data_imports import validate, TABLES
from risk_engine import detect

router = APIRouter(prefix='/api/investigations', tags=['Investigations'])

class Source(BaseModel):
    csv_text: str | None = None

class Record(Source):
    record_id: str
    control_name: str = 'invoice'

class Vendor(Source):
    vendor_id: str

@contextmanager
def active_database(text):
    if text is None:
        with closing(get_connection()) as conn:
            conn.execute('PRAGMA query_only=ON')
            conn.execute('BEGIN')
            yield conn
        return
    rows = validate(text)
    with closing(sqlite3.connect(':memory:')) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        with closing(get_connection()) as source:
            for table in TABLES:
                conn.execute(source.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()[0])
        # Same row-based identifiers as data_imports.analyze.
        for i,r in enumerate(rows,1):
            v,inv=r['vendor_id'],r['invoice_id']; po=f'UPLOAD-PO-{i}'; line=f'UPLOAD-LINE-{i}'
            conn.execute('INSERT OR IGNORE INTO vendors VALUES (?,?,?,?)',(v,v,'Imported',None))
            conn.execute('INSERT INTO purchase_orders VALUES (?,?,?,?,?)',(po,v,r['order_date'],r['approval_date'],None))
            conn.execute('INSERT INTO po_items VALUES (?,?,?,?,?)',(line,po,r['product_name'],r['ordered_quantity'],r['po_unit_price_paise']))
            conn.execute('INSERT INTO goods_receipts VALUES (?,?,?,?)',(f'UPLOAD-GR-{i}',line,r['received_quantity'],r['receipt_date']))
            conn.execute('INSERT INTO invoices VALUES (?,?,?,?)',(inv,v,r['invoice_number'],r['invoice_date']))
            conn.execute('INSERT INTO invoice_items VALUES (?,?,?,?,?,?)',(f'UPLOAD-IL-{i}',inv,line,r['billed_quantity'],r['invoice_unit_price_paise'],r['tax_paise']))
            for j,(d,p) in enumerate([('payment_date','payment_paise'),('second_payment_date','second_payment_paise')],1):
                if r[p]: conn.execute('INSERT INTO payments VALUES (?,?,?,?,?,?)',(f'UPLOAD-PAY-{i}-{j}',inv,r[d],r[p],None,None))
        conn.execute('PRAGMA query_only=ON')
        yield conn

def rows(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql,args)]

def invoice_id(conn, record, control):
    if control in ('quantity_mismatch','unit_price_mismatch'):
        sql='SELECT invoice_id FROM invoice_items WHERE invoice_item_id=?'
    elif control=='payment_before_invoice':
        sql='SELECT invoice_id FROM payments WHERE payment_id=?'
    elif control in ('invoice','duplicate_invoice_number','duplicate_payment'):
        sql='SELECT invoice_id FROM invoices WHERE invoice_id=?'
    else: raise ValueError('Unsupported record type.')
    r=conn.execute(sql,(record,)).fetchone()
    return r[0] if r else None

def evidence(conn, inv):
    r=conn.execute('SELECT i.*,v.vendor_name FROM invoices i JOIN vendors v USING(vendor_id) WHERE invoice_id=?',(inv,)).fetchone()
    if not r: raise HTTPException(404,'Invoice not found in active dataset.')
    lines=rows(conn,'''SELECT il.*,p.product_name,p.quantity AS ordered_quantity,p.unit_price_paise AS po_unit_price_paise,po.po_id,po.order_date,po.approval_date,
       COALESCE((SELECT SUM(g.received_quantity) FROM goods_receipts g WHERE g.po_item_id=p.po_item_id AND g.receipt_date<=i.invoice_date),0) AS received_by_invoice_date
       FROM invoice_items il JOIN po_items p USING(po_item_id) JOIN purchase_orders po USING(po_id) JOIN invoices i USING(invoice_id) WHERE il.invoice_id=?''',(inv,))
    receipts=rows(conn,'''SELECT g.* FROM goods_receipts g WHERE g.po_item_id IN (SELECT po_item_id FROM invoice_items WHERE invoice_id=?) ORDER BY receipt_date,receipt_id''',(inv,))
    payments=rows(conn,'SELECT * FROM payments WHERE invoice_id=? ORDER BY payment_date,payment_id',(inv,))
    total=sum(l['billed_quantity']*l['unit_price_paise']+(l['tax_paise'] or 0) for l in lines); paid=sum(p['amount_paise'] for p in payments)
    related=[f for f in detect(conn) if invoice_id(conn,f['record_id'],f['control_name'])==inv]
    return dict(invoice=dict(r),lines=lines,receipts=receipts,payments=payments,invoice_paise=total,paid_paise=paid,potential_overpayment_paise=max(0,paid-total),outstanding_paise=max(0,total-paid),findings=related)

def vendor_data(conn):
    invoices=rows(conn,'''SELECT i.invoice_id,i.vendor_id,i.invoice_number,i.invoice_date,
        COALESCE(b.amount,0) AS invoice_paise,COALESCE(p.amount,0) AS paid_paise
        FROM invoices i LEFT JOIN (SELECT invoice_id,SUM(billed_quantity*unit_price_paise+COALESCE(tax_paise,0)) amount FROM invoice_items GROUP BY invoice_id) b USING(invoice_id)
        LEFT JOIN (SELECT invoice_id,SUM(amount_paise) amount FROM payments GROUP BY invoice_id) p USING(invoice_id)''')
    by_invoice={i['invoice_id']:i for i in invoices}
    for i in invoices: i.update(findings=0,high_findings=0,potential_overpayment_paise=max(0,i['paid_paise']-i['invoice_paise']))
    for f in detect(conn):
        i=by_invoice.get(invoice_id(conn,f['record_id'],f['control_name']))
        if i: i['findings']+=1; i['high_findings']+=int(f['severity']=='High')
    vendors={v['vendor_id']:dict(v,invoice_count=0,flagged_invoices=0,findings=0,high_findings=0,invoice_paise=0,paid_paise=0,potential_overpayment_paise=0) for v in rows(conn,'SELECT vendor_id,vendor_name FROM vendors')}
    for i in invoices:
        v=vendors[i['vendor_id']];v['invoice_count']+=1;v['flagged_invoices']+=int(i['findings']>0)
        for k in ('findings','high_findings','invoice_paise','paid_paise','potential_overpayment_paise'):v[k]+=i[k]
    for v in vendors.values():v['flagged_rate']=v['flagged_invoices']/v['invoice_count'] if v['invoice_count'] else None
    return sorted(vendors.values(),key=lambda v:(-v['high_findings'],-v['findings'],-v['potential_overpayment_paise'],v['vendor_id'])),invoices

@router.post('/record')
def record(payload: Record):
    try:
        with active_database(payload.csv_text) as conn:
            inv=invoice_id(conn,payload.record_id,payload.control_name)
            if inv is None: raise HTTPException(404,'Record not found in active dataset.')
            return evidence(conn,inv)
    except (ValueError,csv.Error,OverflowError) as e: raise HTTPException(422,str(e)) from e

@router.post('/vendors')
def vendors(payload: Source):
    try:
        with active_database(payload.csv_text) as conn:
            data,_=vendor_data(conn)
            return {'vendors':data,'note':'Review priority by high finding count, total findings and potential overpayment; not a fraud rating.'}
    except (ValueError,csv.Error,OverflowError) as e: raise HTTPException(422,str(e)) from e

@router.post('/vendor')
def vendor(payload: Vendor):
    try:
        with active_database(payload.csv_text) as conn:
            data,invoices=vendor_data(conn)
            v=next((v for v in data if v['vendor_id']==payload.vendor_id),None)
            if v is None: raise HTTPException(404,'Vendor not found in active dataset.')
            return {'vendor':v,'invoices':sorted((i for i in invoices if i['vendor_id']==payload.vendor_id),key=lambda i:(-i['findings'],i['invoice_id']))}
    except (ValueError,csv.Error,OverflowError) as e: raise HTTPException(422,str(e)) from e
