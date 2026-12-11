import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "ledgermatch.db"

DATA_DIR.mkdir(parents=True, exist_ok=True)


def get_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database():
    conn = get_connection()

    try:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS vendors (
                vendor_id TEXT PRIMARY KEY,
                vendor_name TEXT NOT NULL,
                category TEXT,
                payment_terms INTEGER
            );

            CREATE TABLE IF NOT EXISTS purchase_orders (
                po_id TEXT PRIMARY KEY,
                vendor_id TEXT NOT NULL,
                order_date TEXT NOT NULL,
                approval_date TEXT,
                approved_by TEXT,
                FOREIGN KEY (vendor_id)
                    REFERENCES vendors(vendor_id)
            );

            CREATE TABLE IF NOT EXISTS po_items (
                po_item_id TEXT PRIMARY KEY,
                po_id TEXT NOT NULL,
                product_name TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price_paise INTEGER NOT NULL,
                FOREIGN KEY (po_id)
                    REFERENCES purchase_orders(po_id)
            );

            CREATE TABLE IF NOT EXISTS goods_receipts (
                receipt_id TEXT PRIMARY KEY,
                po_item_id TEXT NOT NULL,
                received_quantity INTEGER NOT NULL,
                receipt_date TEXT NOT NULL,
                FOREIGN KEY (po_item_id)
                    REFERENCES po_items(po_item_id)
            );

            CREATE TABLE IF NOT EXISTS invoices (
                invoice_id TEXT PRIMARY KEY,
                vendor_id TEXT NOT NULL,
                invoice_number TEXT NOT NULL,
                invoice_date TEXT NOT NULL,
                FOREIGN KEY (vendor_id)
                    REFERENCES vendors(vendor_id)
            );

            CREATE TABLE IF NOT EXISTS invoice_items (
                invoice_item_id TEXT PRIMARY KEY,
                invoice_id TEXT NOT NULL,
                po_item_id TEXT NOT NULL,
                billed_quantity INTEGER NOT NULL,
                unit_price_paise INTEGER NOT NULL,
                tax_paise INTEGER DEFAULT 0,
                FOREIGN KEY (invoice_id)
                    REFERENCES invoices(invoice_id),
                FOREIGN KEY (po_item_id)
                    REFERENCES po_items(po_item_id)
            );

            CREATE TABLE IF NOT EXISTS payments (
                payment_id TEXT PRIMARY KEY,
                invoice_id TEXT NOT NULL,
                payment_date TEXT NOT NULL,
                amount_paise INTEGER NOT NULL,
                transaction_reference TEXT,
                paid_by TEXT,
                FOREIGN KEY (invoice_id)
                    REFERENCES invoices(invoice_id)
            );

            CREATE TABLE IF NOT EXISTS audit_exceptions (
                exception_id INTEGER PRIMARY KEY AUTOINCREMENT,
                control_name TEXT NOT NULL,
                record_id TEXT NOT NULL,
                description TEXT NOT NULL,
                severity TEXT NOT NULL,
                exposure_paise INTEGER DEFAULT 0,
                status TEXT DEFAULT 'Open',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
        """)

        conn.commit()
        print("LedgerMatch database initialized.")
        print(f"Database location: {DB_PATH}")

    finally:
        conn.close()


if __name__ == "__main__":
    initialize_database()