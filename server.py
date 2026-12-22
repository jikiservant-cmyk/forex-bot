"""Run locally: python server.py (Python 3.10+, no third-party dependencies)."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path

from paper import empty_dashboard

STATIC = Path(__file__).resolve().parent / 'static'
ASSETS = {'/': ('index.html', 'text/html'), '/login': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'),
          '/app.js': ('app.js', 'text/javascript'),
          '/fonts/geist-sans.woff2': ('fonts/geist-sans.woff2', 'font/woff2'),
          '/fonts/geist-mono.woff2': ('fonts/geist-mono.woff2', 'font/woff2')}


class DashboardServer(ThreadingHTTPServer):
    """Local UI preview only, no broker connection or authentication."""
    pass


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, payload, content_type='application/json'):
        if not isinstance(payload, bytes):
            payload = json.dumps(payload, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type if content_type.startswith('font/') else content_type + '; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path == '/api/state':
            self.reply(200, empty_dashboard())
        elif self.path in ASSETS:
            file, content_type = ASSETS[self.path]
            self.reply(200, (STATIC / file).read_bytes(), content_type)
        else:
            self.reply(404, {'error': 'Not found'})

    def do_POST(self):
        if self.path in ('/api/auth/login', '/api/auth/signup'):
            self.reply(503, {'error': 'The local demo has no authentication. Configure the Supabase API to sign in.'})
            return
        if self.path == '/api/replay':
            self.reply(410, {'error': 'Paper replay is unavailable; no market data is loaded.'})
            return
        self.reply(404, {'error': 'Not found'})

    def log_message(self, format, *args):
        if self.path != '/api/state':
            super().log_message(format, *args)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    with DashboardServer((args.host, args.port)) as server:
        print(f'PipLab listening on http://{args.host}:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
