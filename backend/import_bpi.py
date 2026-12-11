"""Import BPI Challenge 2019 XES into a separate SQLite database.
Usage: python import_bpi.py PATH [--limit 5000] (0 = all cases).
Source: https://doi.org/10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1
"""
import argparse
from contextlib import contextmanager
import gzip
from pathlib import Path
import sqlite3
import xml.etree.ElementTree as ET
import zipfile

DB = Path(__file__).resolve().parent.parent / 'data' / 'bpi2019.db'

@contextmanager
def open_xes(path):
    if path.name.lower().endswith('.zip'):
        with zipfile.ZipFile(path) as z:
            members = [n for n in z.namelist() if n.lower().endswith('.xes')]
            if len(members) != 1:
                raise ValueError('ZIP must contain exactly one .xes file; extract it first.')
            with z.open(members[0]) as f:
                yield f
    elif path.name.lower().endswith('.xes.gz'):
        with gzip.open(path, 'rb') as f:
            yield f
    elif path.name.lower().endswith('.xes'):
        with path.open('rb') as f:
            yield f
    else:
        raise ValueError('Use an .xes, .xes.gz or .zip file containing XES.')

def tag(element):
    return element.tag.rsplit('}', 1)[-1]

def attrs(element):
    return {c.get('key'): c.get('value') for c in element if c.get('key') is not None}

def import_log(path, db, limit):
    if limit < 0:
        raise ValueError('Limit must be 0 or positive.')
    db.parent.mkdir(parents=True, exist_ok=True)
    if db.exists():
        raise FileExistsError(f'{db} already exists. Rename it or choose --output for a fresh import.')
    # Exclusive creation avoids overwriting an existing database.
    with db.open('xb'):
        pass
    conn = None
    cases = events = 0
    try:
        conn = sqlite3.connect(db)
        conn.execute('PRAGMA foreign_keys=ON')
        conn.executescript('''
        CREATE TABLE bpi_cases (
          case_id TEXT PRIMARY KEY NOT NULL, purchase_document TEXT, item TEXT,
          item_category TEXT, vendor TEXT, company TEXT, goods_receipt_required TEXT,
          gr_based_invoice_verification TEXT, spend_area TEXT
        );
        CREATE TABLE bpi_events (
          case_id TEXT NOT NULL REFERENCES bpi_cases(case_id),
          event_order INTEGER NOT NULL, activity TEXT NOT NULL, timestamp TEXT,
          actor TEXT, net_worth_eur_anonymized TEXT,
          PRIMARY KEY(case_id,event_order)
        );
        CREATE TABLE bpi_import_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        ''')
        with open_xes(path) as f:
            parser = ET.iterparse(f, events=('start','end'))
            _, root = next(parser)
            if tag(root) != 'log':
                raise ValueError('Input is not an XES log.')
            for kind, element in parser:
                if kind != 'end' or tag(element) != 'trace':
                    continue
                a = attrs(element)
                case_id = a.get('concept:name')
                if not case_id:
                    raise ValueError('Trace without case identifier.')
                conn.execute('INSERT INTO bpi_cases VALUES (?,?,?,?,?,?,?,?,?)', (
                    case_id, a.get('Purchasing Document'), a.get('Item'),
                    a.get('Item Category'), a.get('Vendor'), a.get('Company'),
                    a.get('Goods Receipt'), a.get('GR-Based Inv. Verif.'),
                    a.get('Spend area text')))
                rows = []
                for i, event in enumerate((c for c in element if tag(c) == 'event'), 1):
                    b = attrs(event)
                    if not b.get('concept:name'):
                        raise ValueError(f'Event without activity in {case_id}')
                    rows.append((case_id,i,b['concept:name'], b.get('time:timestamp'),
                                 b.get('User') or b.get('org:resource'),
                                 b.get('Cumulative net worth (EUR)')))
                conn.executemany('INSERT INTO bpi_events VALUES (?,?,?,?,?,?)',rows)
                cases += 1
                events += len(rows)
                root.remove(element)
                element.clear()
                if cases % 10000 == 0:
                    print(f'Imported {cases:,} cases...', flush=True)
                if limit and cases >= limit:
                    break
        if not cases or not events:
            raise ValueError('No usable cases or events found.')
        conn.executemany('INSERT INTO bpi_import_metadata VALUES (?,?)', [
            ('source','BPI Challenge 2019'), ('source_doi','10.4121/uuid:d06aff4b-79f0-45e6-8ec8-e19730c248f1'),
            ('input_file',path.name), ('case_limit',str(limit)),
            ('selection','first cases in file order' if limit else 'full log'),
            ('financial_values','anonymized EUR; not actual losses')])
        conn.execute('CREATE INDEX idx_bpi_activity ON bpi_events(activity)')
        conn.commit()
        print('BPI import completed.')
        print(f'Cases imported: {cases:,}\nEvents imported: {events:,}')
        print('Distinct activities:', conn.execute('SELECT COUNT(DISTINCT activity) FROM bpi_events').fetchone()[0])
        print('\nPurchase categories:')
        for category, n in conn.execute('SELECT COALESCE(item_category,\'Unknown\'),COUNT(*) FROM bpi_cases GROUP BY 1 ORDER BY 2 DESC'):
            print(f'  {category}: {n:,}')
        print('\nMost frequent activities:')
        for activity, n in conn.execute('SELECT activity,COUNT(*) FROM bpi_events GROUP BY 1 ORDER BY 2 DESC LIMIT 10'):
            print(f'  {activity}: {n:,}')
        print(f'\nDatabase: {db}')
    except BaseException:
        if conn is not None:
            conn.close()
            conn = None
        db.unlink(missing_ok=True)
        raise
    finally:
        if conn is not None:
            conn.close()

if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('input', type=Path)
    p.add_argument('--limit', type=int, default=5000)
    p.add_argument('--output', type=Path, default=DB)
    args = p.parse_args()
    if not args.input.is_file():
        p.error(f'Input file not found: {args.input}')
    import_log(args.input, args.output, args.limit)
