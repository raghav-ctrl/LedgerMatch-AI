"""Provision only a new, isolated synthetic demo; never adopt existing user data."""
from contextlib import closing
import hashlib
import hmac
import json
from pathlib import Path
import re

from data_paths import DEFAULT_DATA_DIR

MARKER = '.ledgermatch-demo.json'
VERSION = 1


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _configure_paths(data_dir):
    """Bind legacy modules to one demo directory before any database is opened."""
    import advanced_imports
    import audit_workflow
    import auth
    import database
    import data_paths
    import generate_data
    import import_bpi
    from ml import anomaly_detector
    import procurement_analytics
    import risk_engine

    data_paths.DATA_DIR = data_dir
    database.DATA_DIR = data_dir
    database.DB_PATH = data_dir / 'ledgermatch.db'
    auth.DB_PATH = data_dir / 'auth.db'
    advanced_imports.HISTORY = data_dir / 'import_history.db'
    audit_workflow.DB = data_dir / 'review_history.db'
    generate_data.DATA_DIR = data_dir
    generate_data.LABEL_PATH = data_dir / 'synthetic_ground_truth.json'
    risk_engine.DATA_DIR = data_dir
    anomaly_detector.DATA_DIR = data_dir
    anomaly_detector.LABEL_PATH = generate_data.LABEL_PATH
    procurement_analytics.DB_PATH = data_dir / 'bpi2019.db'
    import_bpi.DB = procurement_analytics.DB_PATH


def _ensure_auditor(username, password):
    import auth

    with closing(auth.connect()) as db:
        users = db.execute('SELECT * FROM users').fetchall()
    if not users:
        auth.create_user(username, 'auditor', password)
        return
    if len(users) != 1 or users[0]['username'] != username or users[0]['role'] != 'auditor':
        raise RuntimeError('Demo authentication store contains an unexpected account. Use a fresh demo directory.')
    user = users[0]
    if not hmac.compare_digest(auth.digest(password, user['salt'], user['iterations']), user['password_hash']):
        raise RuntimeError('Configured demo credentials differ from the demo store. Use a fresh demo directory.')


def initialize_demo(settings):
    """First run seeds and audits; subsequent runs verify provenance and reuse it.

    A missing marker in a nonempty directory always fails closed. Incomplete
    initialization also fails closed rather than deleting or replacing files.
    """
    if not settings.demo_mode:
        return
    data_dir = Path(settings.data_dir).resolve()
    local_dir = DEFAULT_DATA_DIR.resolve()
    if data_dir == local_dir or data_dir.is_relative_to(local_dir):
        raise RuntimeError('Demo mode requires a separate directory outside the local data directory.')
    username = (settings.demo_username or '').strip().lower()
    password = settings.demo_password or ''
    if not re.fullmatch(r'[a-z0-9][a-z0-9_.-]{2,63}', username) or not 12 <= len(password) <= 128:
        raise ValueError('Demo credentials must be supplied through valid environment settings.')
    data_dir.mkdir(parents=True, exist_ok=True)
    entries = list(data_dir.iterdir())
    if any(path.is_symlink() or not path.is_file() for path in entries):
        raise RuntimeError('Demo storage must contain only regular demo files.')
    marker = data_dir / MARKER
    financial = data_dir / 'ledgermatch.db'
    labels = data_dir / 'synthetic_ground_truth.json'
    if not marker.exists() and entries:
        raise RuntimeError('Refusing to initialize a nonempty directory without demo provenance. No existing data was changed.')
    if marker.exists():
        try:
            provenance = json.loads(marker.read_text(encoding='utf-8'))
            valid = (
                provenance['version'] == VERSION
                and provenance['source'] == 'generated-synthetic'
                and provenance['financial_sha256'] == _sha256(financial)
                and provenance['labels_sha256'] == _sha256(labels)
            )
        except (OSError, ValueError, KeyError, TypeError):
            valid = False
        permitted = {MARKER, financial.name, labels.name, 'auth.db', 'auth.db-journal',
                     'review_history.db', 'review_history.db-journal'}
        if not valid or any(path.name not in permitted for path in entries):
            raise RuntimeError('Demo provenance validation failed. No existing data was changed.')
    _configure_paths(data_dir)
    if not marker.exists():
        from generate_data import generate
        from risk_engine import run_audit

        generate()
        run_audit()
        _ensure_auditor(username, password)
        # Exclusive creation prevents accidentally replacing an existing marker.
        with marker.open('x', encoding='utf-8') as handle:
            json.dump({'version': VERSION, 'source': 'generated-synthetic',
                       'financial_sha256': _sha256(financial),
                       'labels_sha256': _sha256(labels)}, handle, indent=2)
    else:
        _ensure_auditor(username, password)
