"""LedgerMatch initial financial controls. Monetary amounts are integer paise.
Run from backend/: python risk_engine.py --evaluate
Ground truth is used only by evaluate(), never by detect() or run_audit().
"""
import argparse
import json
from pathlib import Path
from database import get_connection


def severity(exposure, high=False):
    if high or exposure >= 5_000_000:
        return 'High'
    return 'Medium' if exposure >= 1_000_000 else 'Low'


def detect(conn):
    findings = []

    def add(control, record, description, exposure, high=False):
        exposure = max(0, int(exposure or 0))
        findings.append(dict(control_name=control, record_id=record,
                             description=description, severity=severity(exposure, high),
                             exposure_paise=exposure))

    # Identify later occurrences of the same vendor's normalized invoice number.
    for r in conn.execute('''WITH ranked AS (
        SELECT i.*, ROW_NUMBER() OVER (PARTITION BY vendor_id,
          UPPER(TRIM(invoice_number)) ORDER BY invoice_date, invoice_id) AS rn
        FROM invoices i WHERE TRIM(invoice_number) <> ''
    ) SELECT r.*, COALESCE((SELECT SUM(billed_quantity*unit_price_paise+
        COALESCE(tax_paise,0)) FROM invoice_items WHERE invoice_id=r.invoice_id),0) AS total
      FROM ranked r WHERE rn>1'''):
        add('duplicate_invoice_number', r['invoice_id'],
            f"Repeated invoice number {r['invoice_number']} for {r['vendor_id']}; verify original billing.",
            r['total'], True)

    # Cumulative invoicing versus authorized and received quantity as of invoice date.
    for r in conn.execute('''WITH lines AS (
      SELECT il.*, i.invoice_date, p.quantity AS ordered,
        SUM(il.billed_quantity) OVER (PARTITION BY il.po_item_id
          ORDER BY i.invoice_date, i.invoice_id, il.invoice_item_id ROWS UNBOUNDED PRECEDING) AS cumulative,
        COALESCE((SELECT SUM(g.received_quantity) FROM goods_receipts g
          WHERE g.po_item_id=il.po_item_id AND g.receipt_date<=i.invoice_date),0) AS received
      FROM invoice_items il JOIN invoices i ON i.invoice_id=il.invoice_id
      JOIN po_items p ON p.po_item_id=il.po_item_id
    ) SELECT * FROM lines WHERE cumulative>MIN(ordered,received)'''):
        excess = min(r['billed_quantity'], r['cumulative'] - min(r['ordered'], r['received']))
        add('quantity_mismatch', r['invoice_item_id'],
            f"{excess} units on this invoice line exceed authorized or received quantity as of invoice date.",
            excess * r['unit_price_paise'])

    for r in conn.execute('''SELECT il.*, p.unit_price_paise AS ordered_price
      FROM invoice_items il JOIN po_items p ON p.po_item_id=il.po_item_id
      WHERE il.unit_price_paise<>p.unit_price_paise'''):
        difference = r['unit_price_paise'] - r['ordered_price']
        add('unit_price_mismatch', r['invoice_item_id'],
            f"Invoice unit price differs from PO by INR {difference/100:,.2f}; verify approved price changes.",
            max(0, difference) * r['billed_quantity'])

    # Aggregate invoice lines and payments independently to avoid join multiplication.
    for r in conn.execute('''WITH bills AS (
        SELECT invoice_id, SUM(billed_quantity*unit_price_paise+COALESCE(tax_paise,0)) AS billed
        FROM invoice_items GROUP BY invoice_id
      ), paid AS (SELECT invoice_id, SUM(amount_paise) AS paid, COUNT(*) AS payment_count
        FROM payments GROUP BY invoice_id)
      SELECT b.*, p.paid, p.payment_count FROM bills b JOIN paid p USING(invoice_id)
      WHERE p.paid>b.billed'''):
        excess = r['paid'] - r['billed']
        add('duplicate_payment', r['invoice_id'],
            f"Total payments exceed invoice value by INR {excess/100:,.2f}; investigate overpayment or duplication.",
            excess, True)

    for r in conn.execute('''SELECT p.*, i.invoice_date FROM payments p
      JOIN invoices i ON i.invoice_id=p.invoice_id WHERE p.payment_date<i.invoice_date'''):
        add('payment_before_invoice', r['payment_id'],
            f"Payment {r['payment_date']} precedes invoice {r['invoice_date']}; verify authorized advance.",
            r['amount_paise'])
    return sorted(findings, key=lambda f: (f['control_name'], f['record_id']))


def run_audit():
    conn = get_connection()
    try:
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            findings = detect(conn)
            for f in findings:
                # Preserve investigation status and avoid duplicate rows on rerun.
                existing = conn.execute('''SELECT exception_id FROM audit_exceptions
                  WHERE control_name=? AND record_id=? ORDER BY exception_id LIMIT 1''',
                    (f['control_name'], f['record_id'])).fetchone()
                if existing:
                    conn.execute('''UPDATE audit_exceptions SET description=?, severity=?, exposure_paise=?
                      WHERE exception_id=?''', (f['description'], f['severity'], f['exposure_paise'], existing[0]))
                else:
                    conn.execute('''INSERT INTO audit_exceptions
                      (control_name, record_id, description, severity, exposure_paise)
                      VALUES (:control_name,:record_id,:description,:severity,:exposure_paise)''', f)
        counts = {}
        for f in findings:
            key = f['control_name']
            counts[key] = counts.get(key, 0) + 1
        return {'total_findings': len(findings), 'by_control': counts, 'findings': findings}
    finally:
        conn.close()


def evaluate(findings):
    path = Path(__file__).resolve().parent.parent / 'data' / 'synthetic_ground_truth.json'
    labels = json.loads(path.read_text(encoding='utf-8'))
    expected = {(f['control'], f['record_id']) for f in labels['expected_findings']}
    predicted = {(f['control_name'], f['record_id']) for f in findings}
    tp, fp, fn = len(expected & predicted), len(predicted - expected), len(expected - predicted)
    split = set(labels['legitimate_split_payment_invoices'])
    split_flagged = sorted(record for control, record in predicted if control == 'duplicate_payment' and record in split)
    precision = tp/(tp+fp) if tp+fp else None
    recall = tp/(tp+fn) if tp+fn else None
    return {'true_positives': tp, 'false_positives': fp, 'false_negatives': fn,
            'precision': precision, 'recall': recall,
            'legitimate_split_payments': len(split), 'legitimate_split_payments_flagged': len(split_flagged),
            'unexpected_findings': sorted(predicted-expected), 'missed_findings': sorted(expected-predicted)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evaluate', action='store_true', help='Compare findings to synthetic labels after detection')
    args = parser.parse_args()
    result = run_audit()
    print('Audit completed successfully.')
    print('Total findings:', result['total_findings'])
    for control, count in result['by_control'].items():
        print(f'{control}: {count}')
    if args.evaluate:
        print('Synthetic dataset evaluation:')
        print(json.dumps(evaluate(result['findings']), indent=2))
