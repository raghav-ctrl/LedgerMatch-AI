"""Isolated authentication regression test. Uses a disposable DB, never user data.
Run from backend: python test_auth.py (requires httpx for FastAPI TestClient).
"""
from pathlib import Path
import tempfile
import time
from contextlib import closing
from fastapi import FastAPI
from fastapi.testclient import TestClient
import auth


def main():
    old_path = auth.DB_PATH
    try:
        with tempfile.TemporaryDirectory() as directory:
            auth.DB_PATH = Path(directory) / 'test.db'
            auth._attempts.clear()
            # Deliberately test-only credentials, never provisioned in actual project.
            auth.create_user('test_admin','admin','Test-only-password!123')
            auth.create_user('test_auditor','auditor','Test-only-password!456')
            app = FastAPI()
            auth.install_security(app)
            @app.get('/api/health')
            def health(): return {'status':'ok'}
            @app.get('/api/audit/findings')
            def findings(): return {'findings':[]}
            @app.post('/api/audit/run')
            def run(): return {'status':'ok'}
            @app.delete('/api/datasets/history/{id}')
            def delete(id:str): return {'deleted':id}
            origin = {'Origin':'http://localhost:3000'}
            with TestClient(app, base_url='http://localhost:8000') as client:
                assert client.get('/api/health').status_code == 200
                assert client.get('/api/audit/findings',headers=origin).status_code == 401
                assert client.get('/api/auth/me',headers=origin).status_code == 401
                pre = client.options('/api/audit/run',headers={**origin,'Access-Control-Request-Method':'POST','Access-Control-Request-Headers':'Content-Type'})
                assert pre.status_code==200 and pre.headers['access-control-allow-credentials']=='true'
                def login(name,pw,headers=origin):
                    return client.post('/api/auth/login',json={'username':name,'password':pw},headers=headers)
                assert login('test_admin','wrong').status_code==401
                assert login('test_admin','Test-only-password!123',{'Origin':'https://bad.example'}).status_code==403
                res=login('test_auditor','Test-only-password!456')
                assert res.status_code==200
                assert 'httponly' in res.headers['set-cookie'].lower() and 'samesite=strict' in res.headers['set-cookie'].lower()
                assert client.get('/api/auth/me').json()=={'username':'test_auditor','role':'auditor'}
                assert client.get('/api/audit/findings').status_code==200
                assert client.post('/api/audit/run',headers=origin).status_code==200
                assert client.post('/api/audit/run',headers={'Origin':'https://bad.example'}).status_code==403
                assert client.post('/api/audit/run').status_code==403
                assert client.delete('/api/datasets/history/example',headers=origin).status_code==403
                cookie=client.cookies.get(auth.COOKIE)
                with closing(auth.connect()) as db:
                    assert db.execute('SELECT token_hash FROM sessions').fetchone()[0]!=cookie
                    assert db.execute('SELECT password_hash FROM users WHERE username=?',('test_auditor',)).fetchone()[0]!='Test-only-password!456'
                assert client.post('/api/auth/logout',headers=origin).status_code==200
                assert client.get('/api/audit/findings',headers={'Cookie':f'{auth.COOKIE}={cookie}'}).status_code==401
                assert login('test_admin','Test-only-password!123').status_code==200
                assert client.delete('/api/datasets/history/example',headers=origin).status_code==200
                with closing(auth.connect()) as db,db:
                    db.execute('UPDATE sessions SET expires_at=?',(int(time.time())-1,))
                assert client.get('/api/auth/me').status_code==401
                for _ in range(5): assert login('unknown_user','bad').status_code==401
                assert login('unknown_user','bad').status_code==429
                print('PASS: unauthenticated denial, CORS preflight, wrong password, valid sessions, role checks, origin checks, hashed storage, logout revocation, expiry and login throttling.')
    finally:
        auth.DB_PATH=old_path
        auth._attempts.clear()

if __name__=='__main__': main()
