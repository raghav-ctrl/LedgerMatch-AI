"""Validated operator configuration; cloud settings deliberately fail closed."""
from dataclasses import dataclass, field
from pathlib import Path
import os
import re
from typing import Mapping
from urllib.parse import urlsplit


PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOCAL_DATA_DIR = PROJECT_ROOT / 'data'


@dataclass(frozen=True)
class Settings:
    cloud_mode: bool = False
    demo_mode: bool = False
    allowed_hosts: tuple[str, ...] = ('localhost', '127.0.0.1')
    allowed_origins: tuple[str, ...] = (
        'http://localhost:3000', 'http://127.0.0.1:3000',
        'http://localhost:8000', 'http://127.0.0.1:8000',
    )
    max_request_bytes: int = 3_000_000
    data_dir: Path = LOCAL_DATA_DIR
    static_dir: Path | None = None
    demo_username: str = ''
    demo_password: str = field(default='', repr=False)


def _boolean(env: Mapping[str, str], name: str, default: bool = False) -> bool:
    value = env.get(name)
    if value is None:
        return default
    if value.strip().lower() in ('true', '1'):
        return True
    if value.strip().lower() in ('false', '0'):
        return False
    raise ValueError(f'{name} must be true or false.')


def _csv(env: Mapping[str, str], name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    if name not in env:
        return default
    values = tuple(part.strip() for part in env[name].split(','))
    if not values or any(not part for part in values):
        raise ValueError(f'{name} must be a nonempty comma-separated list.')
    return tuple(dict.fromkeys(values))


def get_settings(environ: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if environ is None else environ
    cloud = _boolean(env, 'LEDGERMATCH_CLOUD_MODE')
    demo = _boolean(env, 'LEDGERMATCH_DEMO_MODE', default=cloud)
    if cloud and not demo:
        raise ValueError('Cloud hosting is restricted to LEDGERMATCH_DEMO_MODE=true.')
    defaults = Settings()
    hosts = tuple(h.lower() for h in _csv(
        env, 'LEDGERMATCH_ALLOWED_HOSTS', () if cloud else defaults.allowed_hosts))
    if not hosts:
        raise ValueError('Set LEDGERMATCH_ALLOWED_HOSTS to your exact cloud hostname.')
    host_pattern = r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*'
    if any(len(h) > 253 or not re.fullmatch(host_pattern, h) for h in hosts):
        raise ValueError('LEDGERMATCH_ALLOWED_HOSTS requires exact hostnames without schemes, ports or wildcards.')
    origins = _csv(env, 'LEDGERMATCH_ALLOWED_ORIGINS', () if cloud else defaults.allowed_origins)
    if not origins:
        raise ValueError('Set LEDGERMATCH_ALLOWED_ORIGINS to your HTTPS website origin.')
    normalized = []
    for origin in origins:
        try:
            parsed = urlsplit(origin)
            port = parsed.port
        except ValueError as exc:
            raise ValueError('Invalid LEDGERMATCH_ALLOWED_ORIGINS URL.') from exc
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ('', '/') or parsed.query or parsed.fragment
                or parsed.hostname.lower() not in hosts
                or (cloud and parsed.scheme != 'https')
                or (port is not None and not 1 <= port <= 65535)):
            raise ValueError('Origins must be HTTP(S) origins matching an allowed host; cloud origins require HTTPS.')
        host = parsed.hostname.lower()
        default_port = 443 if parsed.scheme == 'https' else 80
        suffix = f':{port}' if port is not None and port != default_port else ''
        normalized.append(f'{parsed.scheme}://{host}{suffix}')
    raw_limit = env.get('LEDGERMATCH_MAX_REQUEST_BYTES', str(defaults.max_request_bytes))
    if not raw_limit.isdigit() or not 1 <= int(raw_limit) <= 16_000_000:
        raise ValueError('LEDGERMATCH_MAX_REQUEST_BYTES must be between 1 and 16000000.')
    raw_data = env.get('LEDGERMATCH_DATA_DIR')
    if (cloud or demo) and (not raw_data or not Path(raw_data).is_absolute()):
        raise ValueError('Demo mode requires a separate absolute LEDGERMATCH_DATA_DIR.')
    data_dir = Path(raw_data).resolve() if raw_data else LOCAL_DATA_DIR
    if (cloud or demo) and data_dir.is_relative_to(LOCAL_DATA_DIR.resolve()):
        raise ValueError('Demo data must be outside the existing local data directory.')
    raw_static = env.get('LEDGERMATCH_STATIC_DIR')
    static_dir = Path(raw_static).resolve() if raw_static else None
    username = env.get('LEDGERMATCH_DEMO_USERNAME', '').strip().lower()
    password = env.get('LEDGERMATCH_DEMO_PASSWORD', '')
    if demo:
        if not re.fullmatch(r'[a-z0-9][a-z0-9_.-]{2,63}', username):
            raise ValueError('Set LEDGERMATCH_DEMO_USERNAME (3-64 safe username characters).')
        if not 12 <= len(password) <= 128:
            raise ValueError('Set LEDGERMATCH_DEMO_PASSWORD to a unique 12-128 character secret.')
    return Settings(
        cloud_mode=cloud, demo_mode=demo, allowed_hosts=hosts,
        allowed_origins=tuple(dict.fromkeys(normalized)), max_request_bytes=int(raw_limit),
        data_dir=data_dir, static_dir=static_dir, demo_username=username, demo_password=password,
    )
