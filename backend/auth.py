"""Local-only authentication for LedgerMatch. No native ML dependencies.
Account creation is intentionally an offline operator command, not a public API.
"""
import argparse
from collections import deque
from contextlib import closing
import getpass
import hashlib
import hmac
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from typing import Literal

from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

DB_PATH = Path(__file__).resolve().parent.parent / 'data' / 'auth.db'
COOKIE = 'ledgermatch_session'
ITERATIONS = 600_000
TTL = 8 * 60 * 60
FRONTEND_ORIGINS = ['http://localhost:3000', 'http://127.0.0.1:3000']
TRUSTED_ORIGINS = set(FRONTEND_ORIGINS + ['http://localhost:8000', 'http://127.0.0.1:8000'])
router = APIRouter(prefix='/api/auth', tags=['Authentication'])


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript('''
    CREATE TABLE IF NOT EXISTS users (
      username TEXT PRIMARY KEY, salt TEXT NOT NULL, password_hash TEXT NOT NULL,
      iterations INTEGER NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','auditor'))
    );
    CREATE TABLE IF NOT EXISTS sessions (
      token_hash TEXT PRIMARY KEY, username TEXT NOT NULL REFERENCES users(username) ON DELETE CASCADE,
      expires_at INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
    ''')
    return db


def digest(password, salt, iterations=ITERATIONS):
    return hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), bytes.fromhex(salt), iterations).hex()


def token_hash(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def create_user(username, role, password):
    username = username.strip().lower()
    if not re.fullmatch(r'[a-z0-9][a-z0-9_.-]{2,63}', username):
        raise ValueError('Username must be 3–64 characters: letters, numbers, dot, underscore or hyphen.')
    if role not in ('admin', 'auditor'):
        raise ValueError('Invalid role.')
    if not 12 <= len(password) <= 128:
        raise ValueError('Choose a unique password of 12–128 characters.')
    salt = secrets.token_hex(16)
    with closing(connect()) as db, db:
        try:
            db.execute('INSERT INTO users VALUES(?,?,?,?,?)', (username, salt, digest(password, salt), ITERATIONS, role))
        except sqlite3.IntegrityError as exc:
            raise ValueError('That username already exists. No account was changed.') from exc
    return username


# Bounded, process-local login throttling; reset on process restart.
_attempt_lock = threading.Lock()
_attempts = deque()


def reserve_attempt(username):
    now = time.monotonic()
    with _attempt_lock:
        while _attempts and _attempts[0][0] <= now - 300:
            _attempts.popleft()
        if len(_attempts) >= 30 or sum(u == username for _, u in _attempts) >= 5:
            raise HTTPException(429, 'Too many login attempts. Try again in five minutes.')
        _attempts.append((now, username))


def clear_attempts(username):
    with _attempt_lock:
        kept = [x for x in _attempts if x[1] != username]
        _attempts.clear()
        _attempts.extend(kept)


def get_user(token):
    if not token or len(token) > 128:
        return None
    with closing(connect()) as db:
        row = db.execute('''SELECT u.username,u.role FROM sessions s JOIN users u ON u.username=s.username
                            WHERE s.token_hash=? AND s.expires_at>?''', (token_hash(token), int(time.time()))).fetchone()
        return dict(row) if row else None


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


@router.post('/login')
def login(payload: Login, request: Request, response: Response):
    username = payload.username.strip().lower()
    reserve_attempt(username)
    with closing(connect()) as db, db:
        row = db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
        # Hash even unknown usernames to reduce account enumeration by timing.
        salt = row['salt'] if row else '0' * 32
        expected = row['password_hash'] if row else '0' * 64
        computed = digest(payload.password, salt, row['iterations'] if row else ITERATIONS)
        if not hmac.compare_digest(computed, expected) or not row:
            raise HTTPException(401, 'Invalid username or password.')
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute('DELETE FROM sessions WHERE expires_at<=?', (now,))
        old = request.cookies.get(COOKIE)
        if old and len(old) <= 128:
            db.execute('DELETE FROM sessions WHERE token_hash=?', (token_hash(old),))
        db.execute('INSERT INTO sessions VALUES(?,?,?)', (token_hash(token), username, now+TTL))
    clear_attempts(username)
    # Loopback HTTP development only. Production must use HTTPS + Secure.
    response.set_cookie(COOKIE, token, httponly=True, secure=False, samesite='strict', path='/api', max_age=TTL)
    return {'username': username, 'role': row['role']}


@router.get('/me')
def me(request: Request):
    return request.state.user


@router.post('/logout')
def logout(request: Request, response: Response):
    token = request.cookies.get(COOKIE)
    if token and len(token) <= 128:
        with closing(connect()) as db, db:
            db.execute('DELETE FROM sessions WHERE token_hash=?', (token_hash(token),))
    response.delete_cookie(COOKIE, path='/api', httponly=True, samesite='strict')
    return {'status': 'logged_out'}


def install_security(app: FastAPI):
    """Call once, instead of the existing CORSMiddleware block."""
    app.include_router(router)
    public = {'/', '/api/health', '/docs', '/redoc', '/openapi.json', '/docs/oauth2-redirect'}
    async def guard(request: Request, call_next):
        path = request.url.path.rstrip('/') or '/'
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            if request.headers.get('origin') not in TRUSTED_ORIGINS:
                return JSONResponse({'detail': 'Untrusted request origin.'}, 403, headers={'Cache-Control': 'no-store'})
        if path not in public and path not in ('/api/auth/login', '/api/auth/logout'):
            user = await run_in_threadpool(get_user, request.cookies.get(COOKIE))
            if not user:
                return JSONResponse({'detail': 'Sign in required.'}, 401, headers={'Cache-Control': 'no-store'})
            request.state.user = user
            # All current DELETE operations are privileged; deny new DELETE routes by default.
            if request.method == 'DELETE' and user['role'] != 'admin':
                return JSONResponse({'detail': 'Administrator permission required.'}, 403, headers={'Cache-Control': 'no-store'})
        response = await call_next(request)
        if path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response
    app.middleware('http')(guard)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['localhost', '127.0.0.1'])
    app.add_middleware(CORSMiddleware, allow_origins=FRONTEND_ORIGINS, allow_credentials=True,
                       allow_methods=['GET','HEAD','POST','DELETE','OPTIONS'], allow_headers=['Content-Type'])


def main():
    parser = argparse.ArgumentParser(description='Create LedgerMatch local accounts (trusted machine operator only).')
    sub = parser.add_subparsers(dest='command', required=True)
    create = sub.add_parser('create-user')
    create.add_argument('--username', required=True)
    create.add_argument('--role', choices=['admin', 'auditor'], required=True)
    args = parser.parse_args()
    password = getpass.getpass('Choose password (12–128 characters): ')
    if password != getpass.getpass('Confirm password: '):
        parser.error('Passwords do not match.')
    try:
        username = create_user(args.username, args.role, password)
    except ValueError as exc:
        parser.error(str(exc))
    print(f'Created {args.role} account: {username}')


if __name__ == '__main__':
    main()
