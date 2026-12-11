"""Docker entry point. One worker keeps process-local login throttling effective."""
import os

import uvicorn


def main():
    try:
        port = int(os.environ.get('PORT', '10000'))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError as exc:
        raise ValueError('PORT must be an integer between 1 and 65535.') from exc
    # Render terminates TLS. Cookies remain Secure without trusting client proxy
    # headers; no authentication or origin decision relies on forwarded headers.
    uvicorn.run('main:app', host='0.0.0.0', port=port, workers=1, proxy_headers=False)


if __name__ == '__main__':
    main()
