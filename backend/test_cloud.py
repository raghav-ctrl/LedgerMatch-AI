"""Cloud security regression tests using disposable synthetic data only.

Run from backend: python -m unittest -v test_cloud
The production data directory and credentials are never used by these tests.
"""
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import auth
from config import LOCAL_DATA_DIR, get_settings


ORIGIN = 'https://demo.example'
# Test fixtures only: these credentials are never created in the local application.
USERNAME = 'cloud_test_auditor'
PASSWORD = 'Test-fixture-cloud-password!123'


def cloud_environment(directory, **overrides):
    env = {
        'LEDGERMATCH_CLOUD_MODE': 'true',
        'LEDGERMATCH_DEMO_MODE': 'true',
        'LEDGERMATCH_ALLOWED_HOSTS': 'demo.example',
        'LEDGERMATCH_ALLOWED_ORIGINS': ORIGIN,
        'LEDGERMATCH_DATA_DIR': str(Path(directory).resolve()),
        'LEDGERMATCH_DEMO_USERNAME': USERNAME,
        'LEDGERMATCH_DEMO_PASSWORD': PASSWORD,
    }
    env.update(overrides)
    return env


@contextmanager
def restore_module_paths():
    """Startup binds paths; restore them before disposable directories disappear."""
    import advanced_imports
    import audit_workflow
    import database
    import data_paths
    import generate_data
    import import_bpi
    import procurement_analytics
    import risk_engine
    import ml.anomaly_detector as anomaly_detector

    modules = (auth, advanced_imports, audit_workflow, database, data_paths, generate_data, import_bpi,
               procurement_analytics, risk_engine, anomaly_detector)
    paths = [(module, key, value) for module in modules
             for key, value in vars(module).items() if isinstance(value, Path)]
    try:
        yield
    finally:
        for module, key, value in paths:
            setattr(module, key, value)


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.env = cloud_environment(self.directory)

    def test_local_defaults_and_cloud_secret_redaction(self):
        local = get_settings({})
        self.assertFalse(local.cloud_mode)
        self.assertFalse(local.demo_mode)
        self.assertEqual(local.data_dir, LOCAL_DATA_DIR)
        self.assertNotIn(PASSWORD, repr(get_settings(self.env)))

    def test_cloud_requires_explicit_hosts_origins_and_credentials(self):
        for key in ('LEDGERMATCH_ALLOWED_HOSTS', 'LEDGERMATCH_ALLOWED_ORIGINS',
                    'LEDGERMATCH_DATA_DIR', 'LEDGERMATCH_DEMO_USERNAME',
                    'LEDGERMATCH_DEMO_PASSWORD'):
            with self.subTest(missing=key):
                env = dict(self.env)
                del env[key]
                with self.assertRaises(ValueError):
                    get_settings(env)

    def test_invalid_hostnames_and_origins_fail_closed(self):
        for host in ('*', '*.example', 'https://demo.example', 'demo.example:443', ''):
            with self.subTest(host=host), self.assertRaises(ValueError):
                get_settings({**self.env, 'LEDGERMATCH_ALLOWED_HOSTS': host})
        for origin in ('*', 'null', 'http://demo.example', 'https://other.example',
                       'https://demo.example/path', 'https://demo.example?q=1',
                       'https://user:password@demo.example', 'https://demo.example#part'):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                get_settings({**self.env, 'LEDGERMATCH_ALLOWED_ORIGINS': origin})

    def test_invalid_flags_and_request_limits_are_rejected(self):
        for key, value in (
            ('LEDGERMATCH_CLOUD_MODE', 'enabled'),
            ('LEDGERMATCH_DEMO_MODE', 'false'),
            ('LEDGERMATCH_MAX_REQUEST_BYTES', '0'),
            ('LEDGERMATCH_MAX_REQUEST_BYTES', '-1'),
            ('LEDGERMATCH_MAX_REQUEST_BYTES', '16000001'),
            ('LEDGERMATCH_MAX_REQUEST_BYTES', 'unlimited'),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                get_settings({**self.env, key: value})

    def test_demo_cannot_use_existing_local_data_directory(self):
        for directory in (LOCAL_DATA_DIR, LOCAL_DATA_DIR / 'nested-demo'):
            with self.subTest(directory=directory), self.assertRaises(ValueError):
                get_settings({**self.env, 'LEDGERMATCH_DATA_DIR': str(directory)})


class CloudApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.directory = Path(cls.stack.enter_context(tempfile.TemporaryDirectory()))
        cls.stack.enter_context(restore_module_paths())
        static = cls.directory / 'frontend'
        asset_dir = static / '_next' / 'static'
        asset_dir.mkdir(parents=True)
        (static / 'index.html').write_text('<!doctype html><h1>Synthetic demo fixture</h1>', encoding='utf-8')
        (asset_dir / 'fixture.js').write_text('window.fixture = true;', encoding='utf-8')
        cls.settings = get_settings(cloud_environment(
            cls.directory / 'demo-data', LEDGERMATCH_STATIC_DIR=str(static)))
        from main import create_app
        cls.app = create_app(cls.settings)
        cls.client = cls.stack.enter_context(TestClient(cls.app, base_url=ORIGIN))

    def setUp(self):
        self.client.cookies.clear()
        auth._attempts.clear()

    def login(self):
        response = self.client.post('/api/auth/login', headers={'Origin': ORIGIN},
                                    json={'username': USERNAME, 'password': PASSWORD})
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def test_public_assets_health_and_private_api_boundary(self):
        self.assertEqual(self.client.get('/api/health').status_code, 200)
        home = self.client.get('/')
        self.assertEqual(home.status_code, 200)
        self.assertIn('Synthetic demo fixture', home.text)
        self.assertEqual(self.client.get('/_next/static/fixture.js').status_code, 200)
        for path in ('/api', '/api/audit/findings', '/api/auth/me', '/api/missing.js',
                     '/api//audit/findings'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 401)

    def test_cloud_api_documentation_is_disabled(self):
        for path in ('/docs', '/redoc', '/openapi.json', '/docs/oauth2-redirect'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_untrusted_host_is_rejected_even_on_public_health(self):
        self.assertEqual(self.client.get('/api/health', headers={'Host': 'attacker.example'}).status_code, 400)
        self.assertEqual(self.client.get('/api/health').status_code, 200)

    def test_origin_validation_and_cors_preflight(self):
        payload = {'username': USERNAME, 'password': PASSWORD}
        for headers in ({}, {'Origin': 'https://attacker.example'}, {'Origin': 'null'}):
            with self.subTest(headers=headers):
                self.assertEqual(self.client.post('/api/auth/login', json=payload, headers=headers).status_code, 403)
        preflight = self.client.options('/api/investigations/vendors', headers={
            'Origin': ORIGIN, 'Access-Control-Request-Method': 'POST',
            'Access-Control-Request-Headers': 'Content-Type',
        })
        self.assertEqual(preflight.status_code, 200)
        self.assertEqual(preflight.headers['access-control-allow-origin'], ORIGIN)
        self.assertEqual(preflight.headers['access-control-allow-credentials'], 'true')
        rejected = self.client.options('/api/investigations/vendors', headers={
            'Origin': 'https://attacker.example', 'Access-Control-Request-Method': 'POST',
        })
        self.assertIn(rejected.status_code, (400, 403))
        self.login()
        self.assertEqual(self.client.get('/api/audit/findings',
                                        headers={'Origin': 'https://attacker.example'}).status_code, 403)

    def test_cloud_cookies_are_secure_and_account_is_an_auditor(self):
        response = self.login()
        cookie = response.headers['set-cookie'].lower()
        for attribute in ('secure', 'httponly', 'samesite=strict', 'path=/api'):
            self.assertIn(attribute, cookie)
        self.assertEqual(self.client.get('/api/auth/me').json(),
                         {'username': USERNAME, 'role': 'auditor'})
        logout = self.client.post('/api/auth/logout', headers={'Origin': ORIGIN})
        self.assertEqual(logout.status_code, 200)
        self.assertIn('secure', logout.headers['set-cookie'].lower())
        self.assertEqual(self.client.get('/api/auth/me').status_code, 401)

    def test_demo_mutations_and_saved_datasets_are_denied(self):
        self.login()
        routes = (
            ('POST', '/api/audit/run'),
            ('POST', '/api/imports/analyze'),
            ('POST', '/api/datasets/preview'),
            ('POST', '/api/datasets/analyze'),
            ('DELETE', '/api/datasets/history/example'),
            ('POST', '/api/workflow/update'),
            ('POST', '/api/future-mutation'),
            ('PUT', '/api/workflow/list'),
        )
        for method, path in routes:
            with self.subTest(method=method, path=path):
                response = self.client.request(method, path, json={}, headers={'Origin': ORIGIN})
                self.assertEqual(response.status_code, 403, response.text)
        for path in ('/api/datasets/history', '/api/datasets/history/example'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 403)

    def test_builtin_investigations_and_all_report_formats_work(self):
        self.login()
        headers = {'Origin': ORIGIN}
        vendors = self.client.post('/api/investigations/vendors', json={}, headers=headers)
        self.assertEqual(vendors.status_code, 200, vendors.text)
        vendor_id = vendors.json()['vendors'][0]['vendor_id']
        vendor = self.client.post('/api/investigations/vendor', json={'vendor_id': vendor_id}, headers=headers)
        self.assertEqual(vendor.status_code, 200, vendor.text)
        invoice_id = vendor.json()['invoices'][0]['invoice_id']
        evidence = self.client.post('/api/investigations/record', json={'record_id': invoice_id}, headers=headers)
        self.assertEqual(evidence.status_code, 200, evidence.text)
        self.assertEqual(evidence.json()['invoice']['invoice_id'], invoice_id)
        reviews = self.client.post('/api/workflow/list', json={}, headers=headers)
        self.assertEqual(reviews.status_code, 200, reviews.text)
        self.assertEqual(reviews.json()['invoice_count'], 1000)
        self.assertEqual(reviews.json()['total_findings'], 100)
        for format, content_type in (
            ('csv', 'text/csv'),
            ('xlsx', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('html', 'text/html'),
        ):
            with self.subTest(format=format):
                report = self.client.post('/api/workflow/export', json={'format': format}, headers=headers)
                self.assertEqual(report.status_code, 200, report.text[:200])
                self.assertIn(content_type, report.headers['content-type'])
                self.assertTrue(report.content)

    def test_user_csv_and_dataset_selectors_are_rejected_on_read_operations(self):
        self.login()
        routes = {
            '/api/investigations/vendors': {},
            '/api/investigations/vendor': {'vendor_id': 'anything'},
            '/api/investigations/record': {'record_id': 'anything'},
            '/api/workflow/list': {},
            '/api/workflow/export': {'format': 'csv'},
        }
        selectors = ({'csv_text': ''}, {'csv_text': 'user,provided\ncsv,data'},
                     {'csv_data': 'injected'}, {'dataset_id': 'saved-upload'})
        for path, required in routes.items():
            for source in selectors:
                with self.subTest(path=path, selector=next(iter(source))):
                    response = self.client.post(path, json={**required, **source}, headers={'Origin': ORIGIN})
                    self.assertEqual(response.status_code, 403, response.text)

    def test_missing_bpi_returns_honest_unavailable_response(self):
        self.login()
        for path in ('/api/procurement/summary', '/api/procurement/cases',
                     '/api/procurement/cases/not-present'):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 503)
                self.assertIn('not imported', response.json()['detail'])
        self.assertFalse((self.settings.data_dir / 'bpi2019.db').exists())

    def test_demo_startup_is_idempotent(self):
        import database
        from startup import initialize_demo

        def snapshot():
            with closing(database.get_connection()) as db:
                counts = tuple(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                               for table in ('vendors', 'invoices', 'payments', 'audit_exceptions'))
            with closing(auth.connect()) as db:
                users = tuple(tuple(row) for row in db.execute(
                    'SELECT username,role,password_hash,salt FROM users ORDER BY username'))
            return counts, users

        before = snapshot()
        initialize_demo(self.settings)
        initialize_demo(self.settings)
        self.assertEqual(snapshot(), before)
        self.assertEqual(before[1][0][0:2], (USERNAME, 'auditor'))
        self.assertEqual(len(before[1]), 1)

    def test_unmarked_existing_database_is_never_adopted_or_changed(self):
        from startup import initialize_demo
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'ledgermatch.db'
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE private_ledger (value TEXT)')
                db.execute('INSERT INTO private_ledger VALUES (?)', ('leave this untouched',))
            before = path.read_bytes()
            settings = replace(self.settings, data_dir=Path(directory))
            with self.assertRaises(RuntimeError):
                initialize_demo(settings)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual({p.name for p in Path(directory).iterdir()}, {'ledgermatch.db'})


class RequestSizeTests(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        settings = get_settings(cloud_environment(self.directory, LEDGERMATCH_MAX_REQUEST_BYTES='1024'))
        app = FastAPI()
        auth.install_security(app, settings)

        @app.get('/api/health')
        async def health(request: Request):
            return {'received': len(await request.body())}

        self.client = self.enterContext(TestClient(app, base_url=ORIGIN))

    def test_declared_oversize_request_is_rejected(self):
        self.assertEqual(self.client.request('GET', '/api/health', content=b'x' * 1025).status_code, 413)

    def test_actual_body_limit_does_not_trust_declared_length(self):
        response = self.client.request('GET', '/api/health', content=b'x' * 1025,
                                       headers={'Content-Length': '1'})
        self.assertEqual(response.status_code, 413)

    def test_chunked_request_limit_and_valid_body_replay(self):
        response = self.client.request('GET', '/api/health', content=iter((b'x' * 600, b'y' * 600)))
        self.assertEqual(response.status_code, 413)
        accepted = self.client.request('GET', '/api/health', content=iter((b'x' * 400, b'y' * 400)))
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json()['received'], 800)


if __name__ == '__main__':
    unittest.main(verbosity=2)
