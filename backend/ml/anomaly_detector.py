"""LedgerMatch: pure-Python Isolation Forest; no compiled ML dependencies.
Run from backend: python -m ml.anomaly_detector --evaluate
"""
import argparse
import json
import math
import random
import statistics
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from database import get_connection

LABEL_PATH = Path(__file__).resolve().parents[2] / 'data' / 'synthetic_ground_truth.json'
FEATURES = {
    'log_invoice_value': 'Invoice value (log scale)',
    'billed_quantity': 'Total billed quantity',
    'quantity_gap_ratio': 'Unsupported quantity ratio',
    'price_gap_ratio': 'Absolute PO price deviation ratio',
    'payment_ratio': 'Total payment to invoice ratio',
    'payment_count': 'Number of payments',
    'payment_delay_days': 'Days from invoice to first payment',
    'log_vendor_relative_value': 'Invoice value relative to vendor median (log scale)',
}


def load_features(conn):
    rows = [dict(r) for r in conn.execute("""WITH lines AS (
      SELECT il.*, i.invoice_date, p.quantity AS ordered_qty,
        p.unit_price_paise AS ordered_price,
        SUM(il.billed_quantity) OVER (PARTITION BY il.po_item_id
          ORDER BY i.invoice_date, i.invoice_id, il.invoice_item_id ROWS UNBOUNDED PRECEDING) AS cumulative_qty,
        COALESCE((SELECT SUM(g.received_quantity) FROM goods_receipts g
          WHERE g.po_item_id=il.po_item_id AND g.receipt_date<=i.invoice_date),0) AS received_qty
      FROM invoice_items il JOIN invoices i USING(invoice_id)
      JOIN po_items p USING(po_item_id)
    ), bills AS (
      SELECT invoice_id, SUM(billed_quantity*unit_price_paise+COALESCE(tax_paise,0)) AS invoice_paise,
        SUM(billed_quantity) AS billed_quantity,
        SUM(MAX(0, MIN(billed_quantity, cumulative_qty-MIN(ordered_qty,received_qty)))) AS unsupported_qty,
        SUM(ABS(unit_price_paise-ordered_price)*billed_quantity) AS price_gap_paise,
        SUM(ordered_price*billed_quantity) AS expected_paise
      FROM lines GROUP BY invoice_id
    ), paid AS (
      SELECT invoice_id, SUM(amount_paise) AS paid_paise, COUNT(*) AS payment_count,
        MIN(payment_date) AS first_payment FROM payments GROUP BY invoice_id
    ) SELECT i.invoice_id, i.vendor_id, i.invoice_date, b.invoice_paise, b.billed_quantity, b.unsupported_qty, b.price_gap_paise, b.expected_paise,
      COALESCE(p.paid_paise,0) AS paid_paise, COALESCE(p.payment_count,0) AS payment_count,
      JULIANDAY(p.first_payment)-JULIANDAY(i.invoice_date) AS payment_delay_days
      FROM invoices i JOIN bills b USING(invoice_id) LEFT JOIN paid p USING(invoice_id)
      ORDER BY i.invoice_id""")]
    if len(rows) < 20:
        raise ValueError('At least 20 invoices with line items are required.')
    for r in rows:
        if min(r['invoice_paise'], r['billed_quantity'], r['expected_paise']) <= 0:
            raise ValueError('Validate nonpositive amounts or quantities first.')
        r['log_invoice_value'] = math.log1p(r['invoice_paise']/100)
        r['quantity_gap_ratio'] = r['unsupported_qty']/r['billed_quantity']
        r['price_gap_ratio'] = r['price_gap_paise']/r['expected_paise']
        r['payment_ratio'] = r['paid_paise']/r['invoice_paise']
        r['payment_delay_days'] = r['payment_delay_days'] or 0
    return rows


def feature_matrix(rows, reference):
    groups = defaultdict(list)
    for r in reference:
        groups[r['vendor_id']].append(r['invoice_paise'])
    medians = {v: statistics.median(a) for v,a in groups.items()}
    fallback = statistics.median(r['invoice_paise'] for r in reference)
    matrix = []
    for r in rows:
        relative = math.log1p(r['invoice_paise']/medians.get(r['vendor_id'], fallback))
        values = tuple(float(relative if k == 'log_vendor_relative_value' else r[k]) for k in FEATURES)
        if not all(map(math.isfinite, values)):
            raise ValueError('Nonfinite feature; validate transactions.')
        matrix.append(values)
    return matrix


def average_path(n):
    # Exact harmonic-number correction for an unfinished isolation tree.
    return 0.0 if n <= 1 else 2*sum(1/i for i in range(1,n))-2*(n-1)/n


class IsolationForest:
    def __init__(self, contamination=0.05, trees=150, sample_size=256, seed=42):
        if not 0 < contamination <= .5:
            raise ValueError('contamination must be in (0, 0.5].')
        self.contamination = contamination
        self.trees = trees
        self.sample_size = sample_size
        self.seed = seed

    def _grow(self, rows, depth, rng):
        if len(rows) <= 1 or depth >= self.depth_limit:
            return len(rows)
        candidates = []
        for j in range(len(rows[0])):
            lo = min(r[j] for r in rows)
            hi = max(r[j] for r in rows)
            if lo < hi:
                candidates.append((j, lo, hi))
        if not candidates:
            return len(rows)
        j, lo, hi = rng.choice(candidates)
        cut = lo + rng.random()*(hi-lo)
        # Left <= cut ensures minimum goes left. Guard against roundoff at hi.
        if cut >= hi:
            cut = math.nextafter(hi, lo)
        left = [r for r in rows if r[j] <= cut]
        right = [r for r in rows if r[j] > cut]
        if not left or not right:
            return len(rows)
        return (j, cut, self._grow(left, depth+1, rng), self._grow(right, depth+1, rng))

    def fit(self, x):
        if len(x) < 2:
            raise ValueError('At least two observations required.')
        rng = random.Random(self.seed)
        self.psi = min(self.sample_size, len(x))
        self.depth_limit = math.ceil(math.log2(self.psi))
        self.c = [average_path(n) for n in range(self.psi+1)]
        self.forest = [self._grow(rng.sample(x, self.psi), 0, rng) for _ in range(self.trees)]
        scores = sorted(self.score_samples(x), reverse=True)
        k = max(1, math.ceil(len(x)*self.contamination))
        self.threshold = scores[k-1]
        return self

    def score_samples(self, x):
        scores = []
        for row in x:
            lengths = []
            for tree in self.forest:
                depth = 0
                while isinstance(tree, tuple):
                    j, cut, left, right = tree
                    tree = left if row[j] <= cut else right
                    depth += 1
                lengths.append(depth+self.c[tree])
            scores.append(2**(-statistics.mean(lengths)/self.c[self.psi]))
        return scores

    def flagged(self, scores):
        # Include ties at threshold; the count can exceed the review target.
        return [s >= self.threshold for s in scores]


def rank_anomalies(limit=50, contamination=.05):
    if not 1 <= limit <= 1000:
        raise ValueError('limit must be 1 to 1000.')
    with closing(get_connection()) as conn:
        rows = load_features(conn)
    x = feature_matrix(rows, rows)
    model = IsolationForest(contamination).fit(x)
    scores = model.score_samples(x)
    flagged = model.flagged(scores)
    columns = list(zip(*x))
    medians = [statistics.median(c) for c in columns]
    scales = [statistics.pstdev(c) or 1.0 for c in columns]
    findings = []
    for pos in sorted(range(len(rows)), key=lambda p: (-scores[p], rows[p]['invoice_id'])):
        if not flagged[pos]:
            continue
        if len(findings) >= limit:
            break
        r = rows[pos]
        signals = []
        for j in sorted(range(len(FEATURES)), key=lambda j: -abs(x[pos][j]-medians[j])/scales[j])[:3]:
            if x[pos][j] != medians[j]:
                name = list(FEATURES)[j]
                signals.append(dict(feature=name,label=FEATURES[name],observed=round(x[pos][j],4),reference_median=round(medians[j],4)))
        findings.append(dict(invoice_id=str(r['invoice_id']),vendor_id=str(r['vendor_id']),invoice_amount_paise=int(r['invoice_paise']),paid_amount_paise=int(r['paid_paise']),anomaly_score=round(scores[pos],6),signals=signals))
    return dict(model='Isolation Forest',implementation='pure_python',mode='retrospective_full_dataset',data_source='financial_database',invoices_analyzed=len(rows),contamination=contamination,total_flagged=sum(flagged),returned_findings=len(findings),findings=findings,note='Scores measure unusualness, not fraud probability. Signals are descriptive feature comparisons. Ties may exceed the review target.')


def evaluate(contamination=.05):
    with closing(get_connection()) as conn:
        rows = load_features(conn)
        indices = list(range(len(rows)))
        random.Random(42).shuffle(indices)
        ntest = math.ceil(.30*len(rows))
        test = [rows[i] for i in indices[:ntest]]
        train = [rows[i] for i in indices[ntest:]]
        model = IsolationForest(contamination).fit(feature_matrix(train, train))
        flags = model.flagged(model.score_samples(feature_matrix(test, train)))
        predicted = {r['invoice_id'] for r,f in zip(test,flags) if f}
        labels = json.loads(LABEL_PATH.read_text(encoding='utf-8'))
        line_map = dict(conn.execute('SELECT invoice_item_id, invoice_id FROM invoice_items'))
        pay_map = dict(conn.execute('SELECT payment_id, invoice_id FROM payments'))
    known = defaultdict(set)
    all_ids = {r['invoice_id'] for r in rows}
    for item in labels['expected_findings']:
        key, control = item['record_id'], item['control']
        inv = line_map.get(key) if control in ('quantity_mismatch','unit_price_mismatch') else pay_map.get(key) if control == 'payment_before_invoice' else key
        if inv not in all_ids:
            raise ValueError('Ground truth does not match financial database.')
        known[inv].add(control)
    test_ids = {r['invoice_id'] for r in test}
    expected = set(known) & test_ids
    tp, fp, fn = len(expected & predicted), len(predicted-expected), len(expected-predicted)
    split = set(labels['legitimate_split_payment_invoices']) & test_ids
    by_control = {c:dict(known_test_invoices=sum(c in known[i] for i in expected),flagged_test_invoices=sum(c in known[i] for i in expected & predicted)) for c in sorted({c for cs in known.values() for c in cs})}
    return dict(mode='synthetic_random_holdout',training_invoices=len(train),test_invoices=len(test),known_test_failure_invoices=len(expected),flagged_test_invoices=len(predicted),true_positives=tp,false_positives_against_labels=fp,false_negatives=fn,precision=tp/(tp+fp) if tp+fp else None,recall=tp/(tp+fn) if tp+fn else None,legitimate_split_payments_in_test=len(split),split_payments_flagged=len(split & predicted),by_control=by_control,note='Labels cover injected control failures, not all anomalies. Random synthetic holdout is not production validation.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evaluate',action='store_true')
    args = parser.parse_args()
    result = rank_anomalies(limit=5)
    if args.evaluate:
        result['evaluation'] = evaluate()
    print(json.dumps(result,indent=2))
