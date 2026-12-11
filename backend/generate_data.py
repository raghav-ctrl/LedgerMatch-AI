"""Generate a reproducible, synthetic LedgerMatch purchase-to-pay test dataset.

Place in backend/ next to database.py. Refuses to seed nonempty business tables.
All currency values are integer paise. A uniform 18% tax is a demo assumption,
not a statement of applicable GST law. Labels are for evaluation, not detection.
"""
import json
import random
from datetime import date, timedelta
from pathlib import Path

from database import get_connection, initialize_database

SEED = 42
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
LABEL_PATH = DATA_DIR / "synthetic_ground_truth.json"
PRODUCTS = [
    ("Business laptop", 45000, 85000),
    ("Monitor", 8000, 24000),
    ("Network switch", 5000, 35000),
    ("Office chair", 3500, 12000),
    ("Keyboard", 600, 2500),
    ("Printer", 9000, 28000),
    ("External SSD", 3500, 10000),
    ("UPS", 3000, 15000),
]
TABLES = ("vendors", "purchase_orders", "po_items", "goods_receipts",
          "invoices", "invoice_items", "payments", "audit_exceptions")


def generate():
    initialize_database()
    rng = random.Random(SEED)
    conn = get_connection()
    labels = []
    legitimate = []
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            if any(conn.execute(f"SELECT EXISTS(SELECT 1 FROM {t})").fetchone()[0]
                   for t in TABLES):
                raise SystemExit("Database is not empty. No data changed. "
                                 "Use a fresh test database to generate again.")
            for v in range(1, 51):
                conn.execute("INSERT INTO vendors VALUES (?, ?, ?, ?)", (
                    f"V-{v:03d}", f"Demo Supplier {v:03d}",
                    rng.choice(["IT equipment", "Office supplies", "General supplies"]),
                    rng.choice([15, 30, 45])))

            def mark(control, record, related=None):
                item = {"control": control, "record_id": record}
                if related is not None:
                    item["related_record_id"] = related
                labels.append(item)

            for i in range(1, 1001):
                vendor = f"V-{(i - 1) % 50 + 1:03d}"
                po, line, inv = f"PO-{i:04d}", f"POL-{i:04d}", f"INV-{i:04d}"
                inv_line = f"IL-{i:04d}"
                invoice_no = f"BILL-{i:04d}"
                product, low, high = rng.choice(PRODUCTS)
                qty = rng.randint(5, 30)
                price = rng.randint(low, high) * 100
                order_date = date(2026, 1, 1) + timedelta(days=i // 10)
                approval_date = order_date + timedelta(days=1)
                receipt_date = approval_date + timedelta(days=5)
                invoice_date = receipt_date + timedelta(days=1)
                payment_date = invoice_date + timedelta(days=15)
                received, billed_price = qty, price

                # Independent test scenarios; the engine must not read these labels.
                if 51 <= i <= 70:
                    invoice_no = f"BILL-{i - 50:04d}"
                    mark("duplicate_invoice_number", inv, f"INV-{i - 50:04d}")
                elif 101 <= i <= 120:
                    received = qty - 2
                    mark("quantity_mismatch", inv_line, line)
                elif 121 <= i <= 140:
                    billed_price = price + 50000  # INR 500 more per unit
                    mark("unit_price_mismatch", inv_line, line)
                elif 141 <= i <= 160:
                    mark("duplicate_payment", inv, f"PAY-{i:04d}-B")
                elif 161 <= i <= 180:
                    payment_date = invoice_date - timedelta(days=2)
                    mark("payment_before_invoice", f"PAY-{i:04d}-A", inv)

                taxable = qty * billed_price
                tax = (taxable * 18 + 50) // 100  # round half-up to whole paise
                total = taxable + tax
                conn.execute("INSERT INTO purchase_orders VALUES (?, ?, ?, ?, ?)", (
                    po, vendor, order_date.isoformat(), approval_date.isoformat(), "EMP-APP-01"))
                conn.execute("INSERT INTO po_items VALUES (?, ?, ?, ?, ?)", (
                    line, po, product, qty, price))
                conn.execute("INSERT INTO goods_receipts VALUES (?, ?, ?, ?)", (
                    f"GRN-{i:04d}", line, received, receipt_date.isoformat()))
                conn.execute("INSERT INTO invoices VALUES (?, ?, ?, ?)", (
                    inv, vendor, invoice_no, invoice_date.isoformat()))
                conn.execute("INSERT INTO invoice_items VALUES (?, ?, ?, ?, ?, ?)", (
                    inv_line, inv, line, qty, billed_price, tax))

                def add_payment(suffix, amount, when):
                    conn.execute("INSERT INTO payments VALUES (?, ?, ?, ?, ?, ?)", (
                        f"PAY-{i:04d}-{suffix}", inv, when.isoformat(), amount,
                        f"DEMO-TXN-{i:04d}-{suffix}", "EMP-PAY-01"))

                if 181 <= i <= 200:
                    first = total // 2
                    add_payment("A", first, payment_date)
                    add_payment("B", total - first, payment_date + timedelta(days=5))
                    legitimate.append(inv)
                else:
                    add_payment("A", total, payment_date)
                    if 141 <= i <= 160:
                        add_payment("B", total, payment_date + timedelta(days=1))

            counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                      for t in TABLES}
        # Keep test labels outside the business tables, to avoid leaking answers.
        LABEL_PATH.write_text(json.dumps({
            "source": "synthetic", "seed": SEED,
            "assumptions": {"currency": "INR", "unit": "paise", "demo_tax_percent": 18,
                            "one_line_per_order_and_invoice": True},
            "expected_findings": labels,
            "legitimate_split_payment_invoices": legitimate,
        }, indent=2), encoding="utf-8")
        print("Synthetic dataset generated successfully.")
        for table, count in counts.items():
            print(f"{table}: {count}")
        print(f"Expected control failures: {len(labels)}")
        print(f"Legitimate split-payment invoices: {len(legitimate)}")
        print(f"Ground truth: {LABEL_PATH}")
    finally:
        conn.close()


if __name__ == "__main__":
    generate()
